"""shortproxy: a mitmproxy addon that keeps YouTube Shorts out of the browser.

Four rules, in the order they apply:

1. Refuse every destination that is not YouTube (403), so this is not an open proxy.
2. Redirect Shorts page loads (/shorts/<id>, /shorts, /feed/shorts) to the normal
   player or the home page.
3. Answer requests to the Shorts player API (/youtubei/v1/reel/...) with a 403, so
   in-page navigation to a Short cannot play.
4. Strip Shorts from YouTube's own JSON, both from API responses and from the
   data embedded in HTML pages, so the shelves disappear.

All the decisions live in shorts_filter.py. A filtering error never breaks a page:
the original response is passed through.

Loaded with: mitmdump -s /addon/shortproxy.py
"""
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mitmproxy import http  # noqa: E402

import shorts_filter as sf  # noqa: E402

MAX_BODY = 20 * 1024 * 1024
REFUSAL = b"shortproxy only carries YouTube\n"
REEL_BODY = b'{"error":"shortproxy blocks Shorts"}'


def log(action, flow, removed=0):
    path = flow.request.path.split("?", 1)[0]
    logging.info("shortproxy action=%s host=%s path=%s removed=%d",
                 action, flow.request.pretty_host, path, removed)


def refuse(flow):
    flow.response = http.Response.make(403, REFUSAL, {"Content-Type": "text/plain"})
    log("refused", flow)


def _content_type(flow):
    return flow.response.headers.get("content-type", "").lower()


def _filter_kind(flow):
    """'json', 'html' or None: how this response will be filtered, if at all."""
    if flow.response.status_code != 200:
        return None
    ctype = _content_type(flow)
    if sf.is_filtered_api(flow.request.path) and "json" in ctype:
        return "json"
    if flow.request.method == "GET" and "text/html" in ctype:
        return "html"
    return None


class ShortProxy:
    def http_connect(self, flow: http.HTTPFlow):
        if not sf.is_allowed_host(flow.request.host):
            refuse(flow)

    def request(self, flow: http.HTTPFlow):
        # Also covers plain-HTTP proxy requests, and requests inside a tunnel
        # whose Host header names something else.
        if not sf.is_allowed_host(flow.request.pretty_host):
            refuse(flow)
            return
        if flow.request.method in ("GET", "HEAD"):
            target = sf.redirect_target(flow.request.path)
            if target:
                flow.response = http.Response.make(
                    302, b"", {"Location": target, "Cache-Control": "no-store"})
                log("redirect", flow)
                return
        if sf.is_reel_api(flow.request.path):
            flow.response = http.Response.make(
                403, REEL_BODY, {"Content-Type": "application/json"})
            log("reel_blocked", flow)

    def responseheaders(self, flow: http.HTTPFlow):
        # Stream whatever we will not filter, so large or long-lived bodies are not buffered.
        try:
            length = int(flow.response.headers.get("content-length", "0"))
        except ValueError:
            length = 0
        if _filter_kind(flow) is None or length > MAX_BODY:
            flow.response.stream = True

    def response(self, flow: http.HTTPFlow):
        try:
            kind = _filter_kind(flow)
            if kind is None or flow.response.stream:
                return
            raw = flow.response.raw_content
            if raw is None or len(raw) > MAX_BODY:
                return
            if kind == "json":
                body, n = sf.filter_json_bytes(flow.response.content)
                if n:
                    flow.response.content = body
            else:
                text = flow.response.text
                if text is None:
                    return
                text, n = sf.filter_html(text)
                if n:
                    flow.response.text = text
            if n:
                log("stripped", flow, n)
        except Exception:
            logging.exception("shortproxy filtering failed; passing response through")


addons = [ShortProxy()]
