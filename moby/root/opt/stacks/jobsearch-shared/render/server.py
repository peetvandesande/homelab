"""Tiny render service for the job search pipelines.

POST /docx  {"markdown": str, "reference_docx_b64": str?}  -> .docx bytes
POST /pdf   same body                                     -> PDF bytes, via Gotenberg
POST /letter {"template_b64": str, "fields": {name: str}, "content": str}
                                                          -> PDF bytes, via Gotenberg
POST /yaml  {"yaml": str}                                 -> the document as JSON
GET  /healthz                                             -> ok

/yaml exists because n8n's Code nodes have no YAML parser and the master
CVs are YAML. The reference document travels with the request, so each instance keeps its
own Word template in its repo and this image stays generic. /letter fills
an OpenDocument template (.ott or .odt): each <<name>> with fields[name], and
the paragraph holding <<content>> becomes content's blank-line separated
paragraphs, in that paragraph's style with an empty one between them. Standard library
only; nothing here is reachable from outside the compose networks.
"""
import base64
import io
import json
import os
import re
import subprocess
import tempfile
import urllib.request
import uuid
import zipfile
from xml.sax.saxutils import escape

import yaml
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GOTENBERG = os.environ.get("GOTENBERG_URL", "http://gotenberg:3000")
MAX_BODY = 8 * 1024 * 1024


def to_docx(markdown, reference_b64):
    with tempfile.TemporaryDirectory() as d:
        src, out = os.path.join(d, "cv.md"), os.path.join(d, "cv.docx")
        with open(src, "w", encoding="utf-8") as f:
            f.write(markdown)
        cmd = ["pandoc", src, "-f", "markdown", "-t", "docx", "-o", out]
        if reference_b64:
            ref = os.path.join(d, "reference.docx")
            with open(ref, "wb") as f:
                f.write(base64.b64decode(reference_b64))
            cmd.append("--reference-doc=" + ref)
        subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        with open(out, "rb") as f:
            return f.read()


ODT = "application/vnd.oasis.opendocument.text"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def placeholder(name):
    """<<name>> in content.xml, where the editor may have split it with spans."""
    tags = r"(?:<[^>]*>)*"
    return re.compile(tags.join(["&lt;", "&lt;", *map(re.escape, name), "&gt;", "&gt;"]))


def fill_placeholder(xml, name, value):
    """Each <<name>> becomes value, keeping the tags inside it so the XML
    stays balanced; the value goes where the name started, in its style."""
    def sub(m):
        parts = re.split(r"(<[^>]*>)", m.group(0))
        out, done, text = [], False, 0
        for p in parts:
            if p.startswith("<"):
                out.append(p)
                continue
            text += len(p)
            if not done and text > len("&lt;&lt;"):
                out.append(escape(value))
                done = True
        return "".join(out)
    return placeholder(name).sub(sub, xml)


def fill_content(xml, content):
    m = placeholder("content").search(xml)
    if not m:
        return xml
    start = xml.rfind("<text:p", 0, m.start())
    end = xml.find("</text:p>", m.end()) + len("</text:p>")
    opening = re.match(r"<text:p\b[^>]*>", xml[start:]).group(0)
    paras = [p.strip() for p in re.split(r"\n\s*\n", content.replace("\r\n", "\n")) if p.strip()]
    # Blank paragraphs between them, as the templates space their own.
    body = (opening + "</text:p>").join(
        opening + "<text:line-break/>".join(escape(line) for line in p.split("\n")) + "</text:p>"
        for p in paras)
    return xml[:start] + body + xml[end:]


def to_letter(template_b64, fields, content):
    src = zipfile.ZipFile(io.BytesIO(base64.b64decode(template_b64)))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        # A template converts as a plain document: mimetype first, stored.
        z.writestr(zipfile.ZipInfo("mimetype"), ODT, compress_type=zipfile.ZIP_STORED)
        for item in src.infolist():
            if item.filename == "mimetype":
                continue
            data = src.read(item)
            if item.filename == "content.xml":
                xml = fill_content(data.decode("utf-8"), content)
                for k, v in fields.items():
                    xml = fill_placeholder(xml, k, str(v))
                data = xml.encode("utf-8")
            elif item.filename == "META-INF/manifest.xml":
                data = data.replace(b"opendocument.text-template", b"opendocument.text")
            z.writestr(item, data)
    return out.getvalue()


def to_pdf(doc, filename="cv.docx", ctype=DOCX):
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="files"; filename="{filename}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode() + doc + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        GOTENBERG + "/forms/libreoffice/convert",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/healthz":
            self._send(200, b"ok", "text/plain")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path not in ("/docx", "/pdf", "/yaml", "/letter"):
            return self._send(404, b"not found", "text/plain")
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_BODY:
            return self._send(413, b"body missing or too large", "text/plain")
        try:
            req = json.loads(self.rfile.read(n))
            if self.path == "/yaml":
                doc = yaml.safe_load(req["yaml"])
                return self._send(200, json.dumps(doc, default=str).encode(), "application/json")
            if self.path == "/letter":
                odt = to_letter(req["template_b64"], req.get("fields") or {}, req.get("content") or "")
                return self._send(200, to_pdf(odt, "letter.odt", ODT), "application/pdf")
            docx = to_docx(req["markdown"], req.get("reference_docx_b64"))
            if self.path == "/docx":
                return self._send(200, docx, DOCX)
            return self._send(200, to_pdf(docx), "application/pdf")
        except subprocess.CalledProcessError as e:
            self._send(422, e.stderr or b"pandoc failed", "text/plain")
        except (KeyError, ValueError, yaml.YAMLError, zipfile.BadZipFile) as e:
            self._send(400, f"bad request: {e}".encode(), "text/plain")
        except Exception as e:  # Gotenberg down, timeouts
            self._send(502, str(e).encode(), "text/plain")

    def log_message(self, fmt, *args):
        print("%s %s" % (self.address_string(), fmt % args), flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
