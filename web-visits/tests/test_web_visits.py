import datetime as dt
import importlib.machinery
import importlib.util
import json
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "root/usr/local/bin/web-visits"
loader = importlib.machinery.SourceFileLoader("web_visits", str(PATH))
spec = importlib.util.spec_from_loader("web_visits", loader)
wv = importlib.util.module_from_spec(spec)
loader.exec_module(wv)

DAY = dt.date(2026, 12, 14)
CHROME = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"


def at(hour, minute=0, day=DAY):
    return int(dt.datetime.combine(day, dt.time(hour, minute), wv.TZ).timestamp()) * 10**9


def line(ip="203.0.113.7", path="/", code=200, ua=CHROME, method="GET"):
    return f'{ip} - - [14/Dec/2026:10:00:00 +0000] "{method} {path} HTTP/2.0" {code} 512 "-" "{ua}"'


def day(*lines):
    """These lines at noon, between the probes that show the log is whole."""
    probe = line("198.51.100.1", ua="Blackbox Exporter/0.26")
    return [(at(0, 1), probe), *((at(12) + i, x) for i, x in enumerate(lines)), (at(23, 59), probe)]


class Count(unittest.TestCase):
    def test_a_browser_is_one_visitor_however_many_pages(self):
        got = wv.count(day(line(), line(path="/style.css?v=2"), line(path="/about/?utm=x"), line()))
        self.assertEqual(got, {"visitors": 1, "pages": 3, "paths": {"/": 2, "/about/": 1}})

    def test_a_page_without_anything_else_is_a_bot(self):
        self.assertEqual(wv.count(day(line()))["visitors"], 0)

    def test_bots_the_owner_and_errors_do_not_count(self):
        asset = {"path": "/style.css"}
        got = wv.count(day(
            line(ua="Mozilla/5.0 (compatible; Googlebot/2.1)"), line(ua="Mozilla/5.0 (compatible; Googlebot/2.1)", **asset),
            line("192.168.8.120"), line("192.168.8.120", **asset),
            line("fd33:5692:1834::9"), line("fd33:5692:1834::9", **asset),
            line("203.0.113.8", code=404), line("203.0.113.8", **asset),
            "not a request"))
        self.assertEqual(got, {"visitors": 0, "pages": 0, "paths": {}})

    def test_admin_and_machine_paths_are_not_pages(self):
        got = wv.count(day(*(line(path=p) for p in (
            "/wp-admin/", "/index.php/wp-json/wp/v2/users", "/feed/", "/api/auth/session", "/site.webmanifest"))))
        self.assertEqual(got["pages"], 0)

    def test_a_booking_id_is_not_kept(self):
        got = wv.count(day(line(path="/booking/s3cret?x=1"), line(path="/reschedule/s3cret"), line(path="/a.js")))
        self.assertEqual(got["paths"], {"/booking/…": 1, "/reschedule/…": 1})

    def test_no_address_or_browser_is_kept(self):
        text = json.dumps(wv.count(day(line(), line(path="/a.js"))))
        self.assertNotIn("203.0.113.7", text)
        self.assertNotIn("Chrome", text)

    def test_a_partial_log_is_not_a_quiet_day(self):
        whole = day(line())
        self.assertIsNone(wv.count([]))
        self.assertIsNone(wv.count(whole[1:]))
        self.assertIsNone(wv.count(whole[:-1]))


class CatchUp(unittest.TestCase):
    def setUp(self):
        self.asked = []

    def fetch(self, params):
        self.asked.append(params["start"])
        return [{"values": [(str(t), x) for t, x in day(line(), line(path="/a.js"))
                            if params["start"] <= t < params["end"]]}]

    def test_counts_what_is_missing_and_leaves_the_rest(self):
        state = {s: {} for s in wv.SITES}
        wv.catch_up(state, DAY + dt.timedelta(1), self.fetch)
        self.assertEqual(list(state["sogode.com"]), ["2026-12-14"])
        self.assertEqual(len(self.asked), wv.LOOKBACK * len(wv.SITES))
        self.asked.clear()
        wv.catch_up(state, DAY + dt.timedelta(1), self.fetch)
        self.assertEqual(len(self.asked), (wv.LOOKBACK - 1) * len(wv.SITES))

    def test_pages_of_lines_neither_repeat_nor_drop_any(self):
        held = [(at(1), "a"), (at(1), "b"), (at(2), "c"), (at(2), "d"), (at(3), "e")]

        def fetch(p):
            return [{"values": [(str(t), x) for t, x in held if p["start"] <= t < p["end"]][:p["limit"]]}]
        self.assertEqual(list(wv.loki_lines("x", DAY, fetch, page=3)), held)


def record(visitors, pages=0, paths=None):
    return {"visitors": visitors, "pages": pages, "paths": paths or {}}


class Render(unittest.TestCase):
    def days(self, start, end, visitors):
        return {(start + dt.timedelta(i)).isoformat(): record(visitors) for i in range((end - start).days + 1)}

    def value(self, text, name, period, start):
        prefix = f'{name}{{site="sogode.com",period="{period}",measure="visitors",start="{start}"}} '
        return next((int(x[len(prefix):]) for x in text.splitlines() if x.startswith(prefix)), None)

    def test_a_running_month_compares_with_as_much_of_last_year(self):
        state = {"sogode.com": {**self.days(dt.date(2025, 11, 1), dt.date(2025, 12, 31), 2),
                                **self.days(dt.date(2026, 12, 1), DAY, 3)}}
        out = wv.render(state, DAY + dt.timedelta(1))
        self.assertEqual(self.value(out, "web_visits", "month", "2026-12-01"), 42)
        self.assertEqual(self.value(out, "web_visits_year_before", "month", "2026-12-01"), 28)
        self.assertEqual(self.value(out, "web_visits", "month", "2025-12-01"), 62)

    def test_a_day_compares_with_the_same_weekday(self):
        state = {"sogode.com": {"2025-12-15": record(5), "2026-12-14": record(7)}}
        out = wv.render(state, DAY + dt.timedelta(1))
        self.assertEqual(self.value(out, "web_visits_year_before", "day", "2026-12-14"), 5)

    def test_a_mostly_unrecorded_period_is_not_shown(self):
        state = {"sogode.com": self.days(dt.date(2026, 11, 20), DAY, 3)}
        out = wv.render(state, DAY + dt.timedelta(1))
        self.assertIsNone(self.value(out, "web_visits", "month", "2026-11-01"))
        self.assertIsNone(self.value(out, "web_visits_year_before", "month", "2026-12-01"))

    def test_leap_day_has_no_year_before(self):
        self.assertIsNone(wv.year_before("month", dt.date(2028, 2, 29)))

    def test_freshness_is_the_end_of_the_last_day(self):
        out = wv.render({"sogode.com": {"2026-12-14": record(1, 2, {'/"x"': 2})}}, DAY + dt.timedelta(1))
        end = at(0, day=DAY + dt.timedelta(1)) // 10**9
        self.assertIn(f'web_visits_counted_until_timestamp_seconds{{site="sogode.com"}} {end}', out)
        self.assertIn(r'path="/\"x\""} 2', out)


if __name__ == "__main__":
    unittest.main()
