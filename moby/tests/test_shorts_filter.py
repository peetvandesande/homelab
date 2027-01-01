import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "root", "opt", "stacks", "shortproxy", "addon"))
import shorts_filter as sf  # noqa: E402

VID = "dQw4w9WgXcQ"


def video(i):
    return {"videoRenderer": {"videoId": f"vid{i}", "navigationEndpoint": {"watchEndpoint": {"videoId": f"vid{i}"}}}}


def short_lockup():
    return {"shortsLockupViewModel": {"entityId": "x"}}


class HostTests(unittest.TestCase):
    def test_allowed(self):
        for h in ("youtube.com", "www.youtube.com", "M.YouTube.com", "youtu.be",
                  "www.youtube-nocookie.com", "youtube.com.", "i.ytimg.youtube.com"):
            self.assertTrue(sf.is_allowed_host(h), h)

    def test_refused(self):
        for h in ("notyoutube.com", "youtube.com.evil.example", "evil-youtu.be",
                  "googlevideo.com", "example.org", ""):
            self.assertFalse(sf.is_allowed_host(h), h)


class PathTests(unittest.TestCase):
    def test_redirects(self):
        self.assertEqual(sf.redirect_target(f"/shorts/{VID}"), f"/watch?v={VID}")
        self.assertEqual(sf.redirect_target(f"/shorts/{VID}/"), f"/watch?v={VID}")
        self.assertEqual(sf.redirect_target(f"/shorts/{VID}?t=42&feature=share"), f"/watch?v={VID}&t=42")
        self.assertEqual(sf.redirect_target(f"/shorts/{VID}?t=<x>"), f"/watch?v={VID}")
        self.assertEqual(sf.redirect_target("/shorts"), "/")
        self.assertEqual(sf.redirect_target("/shorts/"), "/")
        self.assertEqual(sf.redirect_target("/feed/shorts"), "/")
        self.assertEqual(sf.redirect_target("/feed/shorts/?x=1"), "/")

    def test_non_matches(self):
        for p in ("/shortsomething", "/watch?v=" + VID, "/", "/feed/subscriptions",
                  "/@chan/shorts", "/results?search_query=shorts"):
            self.assertIsNone(sf.redirect_target(p), p)

    def test_reel_api(self):
        self.assertTrue(sf.is_reel_api("/youtubei/v1/reel/reel_item_watch?prettyPrint=false"))
        self.assertFalse(sf.is_reel_api("/youtubei/v1/browse"))
        self.assertFalse(sf.is_reel_api("/youtubei/v1/reelx"))

    def test_filtered_api(self):
        for n in ("browse", "search", "next", "guide"):
            self.assertTrue(sf.is_filtered_api(f"/youtubei/v1/{n}?key=abc"), n)
        self.assertFalse(sf.is_filtered_api("/youtubei/v1/player"))
        self.assertFalse(sf.is_filtered_api("/youtubei/v1/browse/edit_playlist"))


class StripTests(unittest.TestCase):
    def test_home_feed(self):
        shelf = {"richSectionRenderer": {"content": {"richShelfRenderer": {
            "title": "Shorts", "contents": [{"richItemRenderer": {"content": short_lockup()}}]}}}}
        data = {"contents": {"richGridRenderer": {"contents": [
            {"richItemRenderer": {"content": video(1)}}, shelf,
            {"richItemRenderer": {"content": video(2)}}]}}}
        self.assertEqual(sf.strip_shorts(data), 1)
        items = data["contents"]["richGridRenderer"]["contents"]
        self.assertEqual(len(items), 2)
        self.assertTrue(all("richItemRenderer" in i for i in items))

    def test_wrapped_short_item(self):
        data = {"c": [{"richItemRenderer": {"content": short_lockup()}}, {"richItemRenderer": {"content": video(1)}}]}
        self.assertEqual(sf.strip_shorts(data), 1)
        self.assertEqual(len(data["c"]), 1)

    def test_search(self):
        data = {"sections": [{"itemSectionRenderer": {"contents": [
            {"reelShelfRenderer": {"items": [{"reelItemRenderer": {}}]}}, video(1)]}}]}
        self.assertEqual(sf.strip_shorts(data), 1)
        contents = data["sections"][0]["itemSectionRenderer"]["contents"]
        self.assertEqual(contents, [video(1)])

    def test_emptied_section_removed_preexisting_kept(self):
        data = {"sections": [
            {"itemSectionRenderer": {"contents": [{"reelShelfRenderer": {}}]}},
            {"itemSectionRenderer": {"contents": []}},
            {"itemSectionRenderer": {"contents": [video(1)]}},
        ]}
        self.assertEqual(sf.strip_shorts(data), 2)
        self.assertEqual(data["sections"], [
            {"itemSectionRenderer": {"contents": []}},
            {"itemSectionRenderer": {"contents": [video(1)]}},
        ])

    def test_reel_endpoint_video(self):
        reel = {"videoRenderer": {"navigationEndpoint": {"reelWatchEndpoint": {"videoId": VID}}}}
        lockup = {"lockupViewModel": {"rendererContext": {"commandContext": {"onTap": {
            "innertubeCommand": {"reelWatchEndpoint": {}}}}}}}
        data = {"c": [reel, lockup, video(1)]}
        self.assertEqual(sf.strip_shorts(data), 2)
        self.assertEqual(data["c"], [video(1)])

    def test_deep_descendant_does_not_remove_container(self):
        data = {"c": [{"videoRenderer": {"menu": {"reelWatchEndpoint": {}}}}]}
        self.assertEqual(sf.strip_shorts(data), 0)
        self.assertEqual(len(data["c"]), 1)

    def test_navigation(self):
        ok_entry = {"guideEntryRenderer": {"navigationEndpoint": {"browseEndpoint": {"browseId": "FEsubscriptions"}}}}
        data = {
            "items": [
                {"guideEntryRenderer": {"navigationEndpoint": {"browseEndpoint": {"browseId": "FEshorts"}}}},
                ok_entry,
                {"pivotBarItemRenderer": {"pivotIdentifier": "FEshorts"}},
            ],
            "tabs": [
                {"tabRenderer": {"endpoint": {"commandMetadata": {"webCommandMetadata": {"url": "/@x/shorts"}}}}},
                {"tabRenderer": {"endpoint": {"commandMetadata": {"webCommandMetadata": {"url": "/@x/videos"}}}}},
            ],
            "chips": [
                {"chipCloudChipRenderer": {"text": {"simpleText": "Shorts"}}},
                {"chipCloudChipRenderer": {"text": {"runs": [{"text": "Shorts"}]}}},
                {"chipCloudChipRenderer": {"text": {"simpleText": "Shorts and more"}}},
                {"chipCloudChipRenderer": {"text": {"simpleText": "Music"}}},
            ],
        }
        self.assertEqual(sf.strip_shorts(data), 5)
        self.assertEqual(data["items"], [ok_entry])
        self.assertEqual(len(data["tabs"]), 1)
        self.assertEqual(len(data["chips"]), 2)


class JsonBytesTests(unittest.TestCase):
    def test_unchanged_when_nothing_matches(self):
        body = b'{ "a": [1, 2],  "b": "\\u00e9" }'
        out, n = sf.filter_json_bytes(body)
        self.assertEqual((out, n), (body, 0))

    def test_invalid_json(self):
        body = b"{not json"
        self.assertEqual(sf.filter_json_bytes(body), (body, 0))

    def test_stripped_compact(self):
        body = json.dumps({"c": [short_lockup(), {"x": "é"}]}).encode()
        out, n = sf.filter_json_bytes(body)
        self.assertEqual(n, 1)
        self.assertEqual(out, '{"c":[{"x":"é"}]}'.encode("utf-8"))


class HtmlTests(unittest.TestCase):
    def data(self):
        return {"c": [short_lockup(), {"videoRenderer": {"title": "a </script> b\u2028"}}]}

    def test_desktop_round_trip(self):
        page = ("<html><script>var ytInitialData = " + json.dumps(self.data(), ensure_ascii=False)
                + ";</script><script>var other = 1;</script></html>")
        out, n = sf.filter_html(page)
        self.assertEqual(n, 1)
        self.assertEqual(out.count("</script>"), 2)
        self.assertNotIn("shortsLockupViewModel", out)
        start = out.index("{")
        start = out.index("ytInitialData = ") + len("ytInitialData = ")
        obj, _ = json.JSONDecoder().raw_decode(out, start)
        self.assertEqual(obj["c"][0]["videoRenderer"]["title"], "a </script> b\u2028")
        self.assertTrue(out.endswith(";</script><script>var other = 1;</script></html>"))

    def test_guide_data(self):
        g = {"items": [{"guideEntryRenderer": {"navigationEndpoint": {"browseEndpoint": {"browseId": "FEshorts"}}}}]}
        page = "<script>var ytInitialGuideData = " + json.dumps(g) + ";</script>"
        out, n = sf.filter_html(page)
        self.assertEqual(n, 1)
        self.assertIn('"items":[]', out)

    def test_unchanged(self):
        for page in ("<html>nothing here</html>",
                     "<script>var ytInitialData = " + json.dumps({"c": [video(1)]}) + ";</script>",
                     "<script>var ytInitialData = {broken;</script>"):
            self.assertEqual(sf.filter_html(page), (page, 0))

    def test_mobile_string_form(self):
        js = "".join(c if c.isalnum() or c == " " else "\\x%02x" % ord(c) for c in json.dumps(self.data()))
        page = "<script>var ytInitialData = '" + js + "';</script>"
        out, n = sf.filter_html(page)
        self.assertEqual(n, 1)
        self.assertTrue(out.endswith("';</script>"))
        quoted = out[out.index("'") + 1:out.rindex("'")]
        obj = json.loads(sf._js_unescape(quoted))
        self.assertEqual(len(obj["c"]), 1)


if __name__ == "__main__":
    unittest.main()
