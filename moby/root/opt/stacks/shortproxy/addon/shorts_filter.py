"""Pure-stdlib logic for shortproxy: what counts as YouTube, and how to strip Shorts.

No mitmproxy import here, so the tests run anywhere. Every function fails open:
when in doubt the original data is returned untouched.

The key names below are written from memory of YouTube's InnerTube JSON and have
not been checked against the live site. They are deliberately plain module-level
sets so that they are easy to extend when YouTube renames something.
"""
import json
import re
from urllib.parse import parse_qs, quote, urlsplit

ALLOWED_SUFFIXES = ("youtube.com", "youtu.be", "youtube-nocookie.com")

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
TIME_PARAM = re.compile(r"[0-9hms]{1,12}")

FILTERED_API_PATHS = frozenset(
    "/youtubei/v1/" + name for name in ("browse", "search", "next", "guide")
)
REEL_API_PREFIX = "/youtubei/v1/reel/"

# A list element keyed by one of these is a Short and is removed outright.
SHORTS_ITEM_KEYS = frozenset({"reelShelfRenderer", "reelItemRenderer", "shortsLockupViewModel"})
# A shelf is removed when anything inside it is one of these markers.
SHORTS_MARKER_KEYS = frozenset({"shortsLockupViewModel", "reelItemRenderer", "reelWatchEndpoint"})
SHELF_KEYS = frozenset({"richShelfRenderer", "gridShelfViewModel", "shelfRenderer"})
# Wrappers whose `content` is removed with the thing they wrap.
WRAPPER_KEYS = frozenset({"richSectionRenderer", "richItemRenderer"})
# Video renderers removed when their own endpoint is a reelWatchEndpoint.
VIDEO_KEYS = frozenset({
    "videoRenderer", "compactVideoRenderer", "gridVideoRenderer",
    "videoWithContextRenderer", "lockupViewModel",
})
# Where a video renderer keeps its own endpoint, as paths of keys.
ENDPOINT_PATHS = (
    ("navigationEndpoint",),
    ("onTap",),
    ("rendererContext", "commandContext", "onTap", "innertubeCommand"),
)
REEL_ENDPOINT_KEY = "reelWatchEndpoint"
SHORTS_BROWSE_ID = "FEshorts"
NAV_ENTRY_KEYS = frozenset({"guideEntryRenderer", "pivotBarItemRenderer"})
TAB_KEY = "tabRenderer"
CHIP_KEY = "chipCloudChipRenderer"
SECTION_KEY = "itemSectionRenderer"


def is_allowed_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == s or host.endswith("." + s) for s in ALLOWED_SUFFIXES)


def _path_only(path: str) -> str:
    return path.split("?", 1)[0].split("#", 1)[0]


def redirect_target(path: str):
    """Where a Shorts page load should go instead, or None."""
    parts = urlsplit(path)
    segs = [s for s in parts.path.split("/") if s]
    if segs == ["shorts"] or segs == ["feed", "shorts"]:
        return "/"
    if len(segs) == 2 and segs[0] == "shorts":
        if not VIDEO_ID.fullmatch(segs[1]):
            return "/"
        target = "/watch?v=" + segs[1]
        t = parse_qs(parts.query).get("t", [""])[0]
        if TIME_PARAM.fullmatch(t):
            target += "&t=" + quote(t)
        return target
    return None


def is_reel_api(path: str) -> bool:
    return _path_only(path).startswith(REEL_API_PREFIX)


def is_filtered_api(path: str) -> bool:
    return _path_only(path).rstrip("/") in FILTERED_API_PATHS


# ---- JSON stripping -------------------------------------------------------

def _get(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _contains_key(obj, keys) -> bool:
    if isinstance(obj, dict):
        return any(k in keys or _contains_key(v, keys) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_contains_key(v, keys) for v in obj)
    return False


def _has_reel_endpoint(renderer) -> bool:
    for path in ENDPOINT_PATHS:
        ep = _get(renderer, *path)
        if isinstance(ep, dict) and REEL_ENDPOINT_KEY in ep:
            return True
    return False


def _chip_text(chip):
    text = chip.get("text")
    if isinstance(text, dict):
        if "simpleText" in text:
            return text["simpleText"]
        runs = text.get("runs")
        if isinstance(runs, list):
            return "".join(r.get("text", "") for r in runs if isinstance(r, dict))
    return text if isinstance(text, str) else None


def _is_short(el: dict) -> bool:
    """True when this list element is a Shorts item, or a wrapper around one."""
    for key, val in el.items():
        if key in SHORTS_ITEM_KEYS:
            return True
        if not isinstance(val, dict):
            continue
        if key in SHELF_KEYS and _contains_key(val, SHORTS_MARKER_KEYS):
            return True
        if key in WRAPPER_KEYS and isinstance(val.get("content"), dict) and _is_short(val["content"]):
            return True
        if key in VIDEO_KEYS and _has_reel_endpoint(val):
            return True
        if key in NAV_ENTRY_KEYS and (
            _get(val, "navigationEndpoint", "browseEndpoint", "browseId") == SHORTS_BROWSE_ID
            or val.get("pivotIdentifier") == SHORTS_BROWSE_ID
        ):
            return True
        if key == TAB_KEY:
            url = _get(val, "endpoint", "commandMetadata", "webCommandMetadata", "url")
            if isinstance(url, str) and _path_only(url).rstrip("/").endswith("/shorts"):
                return True
        if key == CHIP_KEY and _chip_text(val) == "Shorts":
            return True
    return False


def _section_len(el):
    contents = _get(el, SECTION_KEY, "contents")
    return len(contents) if isinstance(contents, list) else 0


def strip_shorts(obj) -> int:
    """Remove Shorts from a decoded JSON value in place; return how many elements went.

    Only list elements are ever removed, and never the top-level value's own
    container. A section is dropped only if this call emptied it.
    """
    if isinstance(obj, dict):
        return sum(strip_shorts(v) for v in obj.values())
    if not isinstance(obj, list):
        return 0
    removed = 0
    kept = []
    for el in obj:
        if isinstance(el, dict):
            if _is_short(el):
                removed += 1
                continue
            before = _section_len(el)
            removed += strip_shorts(el)
            if before and not _section_len(el):
                removed += 1
                continue
        else:
            removed += strip_shorts(el)
        kept.append(el)
    if len(kept) != len(obj):
        obj[:] = kept
    return removed


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def filter_json_bytes(body: bytes):
    try:
        data = json.loads(body)
        n = strip_shorts(data)
        if not n:
            return body, 0
        return _dumps(data).encode("utf-8"), n
    except (ValueError, RecursionError):
        return body, 0


# ---- HTML -----------------------------------------------------------------

_ASSIGN = re.compile(r"\b(?:ytInitialData|ytInitialGuideData)\s*=\s*")
_JS_ESCAPE = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)", re.S)
_JS_SIMPLE = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def _embed_json(obj) -> str:
    """Serialise for a <script> element: no early </script>, no JS line terminators."""
    return (_dumps(obj).replace("</", "<\\/")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _js_unescape(s: str) -> str:
    def repl(m):
        e = m.group(1)
        if e[0] in "xu" and len(e) > 1:
            return chr(int(e[1:], 16))
        return _JS_SIMPLE.get(e, e)
    return _JS_ESCAPE.sub(repl, s)


def _js_string_end(text: str, start: int) -> int:
    """Index of the closing quote of the JS string literal opening at `start`."""
    quote_char = text[start]
    i = start + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == quote_char:
            return i
        else:
            i += 1
    raise ValueError("unterminated string")


def _embed_js_string(obj) -> str:
    """The mobile form: everything but ASCII letters, digits and space as \\xNN."""
    s = json.dumps(obj, ensure_ascii=True, separators=(",", ":"))
    return "".join(c if (c.isascii() and c.isalnum()) or c == " " else "\\x%02x" % ord(c) for c in s)


def filter_html(text: str):
    """Strip Shorts from the initial-data objects embedded in a YouTube page.

    Handles the desktop form `ytInitialData = {...};` and the mobile form
    `ytInitialData = '\\x7b\\x22...';` (a quoted JS string with \\xNN escapes).
    """
    edits = []
    decoder = json.JSONDecoder()
    for m in _ASSIGN.finditer(text):
        start = m.end()
        try:
            if text.startswith("{", start):
                obj, stop = decoder.raw_decode(text, start)
                n = strip_shorts(obj)
                new = _embed_json(obj)
            elif text[start:start + 1] in ("'", '"'):
                end = _js_string_end(text, start)
                obj = json.loads(_js_unescape(text[start + 1:end]))
                n = strip_shorts(obj)
                stop = end + 1
                new = "'" + _embed_js_string(obj) + "'"
            else:
                continue
        except (ValueError, RecursionError):
            continue
        if n:
            edits.append((start, stop, new, n))
    if not edits:
        return text, 0
    for start, stop, new, _ in reversed(edits):
        text = text[:start] + new + text[stop:]
    return text, sum(e[3] for e in edits)
