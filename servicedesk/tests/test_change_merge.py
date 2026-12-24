"""Tests for change-merge. Run: python3 -m unittest discover -s servicedesk/tests

GLPI and Forgejo are local HTTP servers, the action log is a script that writes its arguments to a
file, and the clock is moved by hand.
"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import re
import stat
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "root/usr/local/bin/change-merge"
loader = importlib.machinery.SourceFileLoader("change_merge", str(SCRIPT))
spec = importlib.util.spec_from_loader("change_merge", loader)
cm = importlib.util.module_from_spec(spec)
loader.exec_module(cm)

REPO = "peet/homelab"
OWNER = 7          # peet in GLPI
DESK = 9           # the service-desk account


class Web:
    """A server on a free port. answer() gives (status, JSON-able or text)."""

    def __init__(self):
        self.calls, self.down = [], False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                size = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(size) if size else b""
                parsed = urllib.parse.urlsplit(self.path)
                body = None
                if raw:
                    body = json.loads(raw) if self.headers.get("Content-Type", "").startswith("application/json") \
                        else dict(urllib.parse.parse_qsl(raw.decode()))
                outer.calls.append((self.command, parsed.path, body, dict(self.headers), parsed.query))
                status, reply = (503, {"error": "down"}) if outer.down else outer.answer(self.command, parsed.path, body, parsed.query)
                data = reply.encode() if isinstance(reply, str) else (json.dumps(reply).encode() if reply is not None else b"")
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PATCH = handle_any

            def log_message(self, *args):
                pass
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def to(self, method, path):
        return [c for c in self.calls if c[0] == method and c[1] == path]


class Glpi(Web):
    def __init__(self):
        super().__init__()
        self.changes = {}

    def add(self, number=4, content=None, status=1):
        self.changes[number] = {"id": number, "name": "Update a thing", "is_deleted": False, "global_validation": 1,
                                "content": content, "status": {"id": status}, "validations": [], "followups": []}
        return self.changes[number]

    def ask(self, number=4, kind="User", who=OWNER, status=2):
        """An approval request. GLPI works out the change's global status from them."""
        c = self.changes[number]
        c["validations"].append({"id": 100 + len(c["validations"]), "requested_approver_type": kind,
                                 "requested_approver_id": who, "status": status})
        self.recount(c)
        return c["validations"][-1]

    def answer_all(self, number=4, status=3):
        c = self.changes[number]
        for v in c["validations"]:
            v["status"] = status
        self.recount(c)

    def recount(self, c):
        states = {v["status"] for v in c["validations"]}
        c["global_validation"] = 1 if not states else 4 if 4 in states else 2 if 2 in states else 3

    def said(self, number=4):
        return " | ".join(self.changes[number]["followups"])

    def answer(self, method, path, body, query):
        if path == "/token":
            return 200, {"access_token": "t", "expires_in": 3600}
        if path == "/Assistance/Change" and method == "GET":
            return 206, [{k: v for k, v in c.items() if k not in ("validations", "followups")}
                         for c in self.changes.values() if c["status"]["id"] not in (5, 6)]
        found = re.fullmatch(r"/Assistance/Change/(\d+)/Timeline/(Validation|Followup)", path)
        if not found or int(found.group(1)) not in self.changes:
            return 404, None
        c = self.changes[int(found.group(1))]
        if found.group(2) == "Validation":
            return 200, [{"type": "Validation", "item": dict(v)} for v in c["validations"]]
        c["followups"].append(body["content"])
        return 201, {"id": len(c["followups"])}


def diff(added="+new line", blob="1111111", at=10):
    return (f"diff --git a/x.yml b/x.yml\nindex {blob}..2222222 100644\n--- a/x.yml\n+++ b/x.yml\n"
            f"@@ -{at},3 +{at},4 @@ context\n unchanged\n-old line\n{added}\n unchanged\n")


class Forgejo(Web):
    def __init__(self):
        super().__init__()
        self.main = "m1"
        self.pulls, self.diffs, self.checks = {}, {}, {}
        self.merge_reply, self.update_reply = (200, None), (200, None)

    def add(self, number=131, body="Change: https://itsm.example/front/change.form.php?id=4", head="h1", checks="success", **more):
        self.pulls[number] = dict({"number": number, "title": "glpi-agent: 1.22", "body": body, "state": "open", "merged": False,
                                   "draft": False, "html_url": f"https://git.example/{REPO}/pulls/{number}", "merge_base": self.main,
                                   "additions": 3, "deletions": 1, "changed_files": 2,
                                   "head": {"ref": "branch", "sha": head, "repo": {"full_name": REPO}},
                                   "base": {"ref": "main", "sha": self.main, "repo": {"default_branch": "main"}}}, **more)
        self.diffs[number] = diff()
        self.checks[head] = checks
        return self.pulls[number]

    def push(self, number=131, head="h2", text=None, checks="success"):
        """A new commit on the branch, with a new diff or the same one."""
        self.pulls[number]["head"]["sha"] = head
        self.checks[head] = checks
        if text is not None:
            self.diffs[number] = text

    def answer(self, method, path, body, query):
        path = path.removeprefix("/api/v1")
        if path == f"/repos/{REPO}/branches/main":
            return 200, {"commit": {"id": self.main}}
        status = re.fullmatch(rf"/repos/{REPO}/commits/(\w+)/status", path)
        if status:
            return 200, {"state": self.checks.get(status.group(1), "pending")}
        comment = re.fullmatch(rf"/repos/{REPO}/issues/(\d+)/comments", path)
        if comment:
            return 201, {"id": 1}
        found = re.fullmatch(rf"/repos/{REPO}/pulls/(\d+)(\.diff|/merge|/update)?", path)
        if not found or int(found.group(1)) not in self.pulls:
            return 404, {"message": "not found"}
        number, tail = int(found.group(1)), found.group(2)
        p = self.pulls[number]
        if tail == ".diff":
            return 200, self.diffs[number]
        if tail == "/update":
            if self.update_reply[0] == 200:   # a rebase: a new commit on main's tip, the same change
                p["merge_base"] = self.main
                self.push(number, head=p["head"]["sha"] + "r", text=diff(blob="9999999", at=40), checks="pending")
            return self.update_reply
        if tail == "/merge":
            if self.merge_reply[0] == 200:
                p.update(merged=True, state="closed")
            return self.merge_reply
        return 200, p


class Base(unittest.TestCase):
    listed = f"<p>Update the agent.</p><p>Pull request: https://git.example/{REPO}/pulls/131</p>"

    def setUp(self):
        self.g, self.f = Glpi(), Forgejo()
        self.dir = tempfile.TemporaryDirectory()
        self.now = 1_800_000_000.0
        self.actions = os.path.join(self.dir.name, "actions")
        self.log = os.path.join(self.dir.name, "action-log")
        self.action_log_works(True)
        self.addCleanup(self.close)
        self.m = self.merger()

    def close(self):
        self.g.stop()
        self.f.stop()
        self.dir.cleanup()

    def action_log_works(self, works):
        with open(self.log, "w") as f:
            f.write(f'#!/bin/sh\necho "$* trigger=$ACTION_TRIGGER commit=$ACTION_COMMIT actor=$ACTION_ACTOR" >> {self.actions}\necho id-1\n'
                    if works else "#!/bin/sh\necho no journal >&2\nexit 1\n")
        os.chmod(self.log, stat.S_IRWXU)

    def merger(self, mode="live"):
        return cm.Merger({"glpi": {"url": self.g.url, "client_id": "c", "client_secret": "s", "username": "service-desk",
                                   "password": "p", "users": {"peet": OWNER}},
                          "forgejo_url": "https://git.example", "forgejo_token": "tok", "repos": [REPO], "mode": mode,
                          "change_url": "https://itsm.example/front/change.form.php?id={id}",
                          "state": os.path.join(self.dir.name, "state.json"), "prom": os.path.join(self.dir.name, "m.prom"),
                          "action_log": self.log}, clock=lambda: self.now)

    def run_once(self, seconds=60):
        self.now += seconds
        return self.m.run()

    def approved_change(self, **pull):
        self.g.add(content=self.listed)
        self.f.add(**pull)
        self.g.ask()
        self.g.answer_all()

    def merges(self):
        return self.f.to("POST", f"/api/v1/repos/{REPO}/pulls/131/merge")

    def recorded(self):
        try:
            with open(self.actions) as f:
                return f.read()
        except OSError:
            return ""

    def metric(self, name):
        with open(os.path.join(self.dir.name, "m.prom")) as f:
            return float(re.search(rf"^change_merge_{name} (\S+)$", f.read(), re.M).group(1))


# Forgejo is reached at the address the change must name, so the tests send that name to the local server.
_real_http = cm.http


class Merging(Base):
    def setUp(self):
        super().setUp()
        cm.http = lambda method, url, *a, **kw: _real_http(method, url.replace("https://git.example", self.f.url), *a, **kw)
        self.addCleanup(lambda: setattr(cm, "http", _real_http))

    def test_an_approved_change_merges_its_pull_request_at_the_approved_commit(self):
        self.approved_change()
        self.assertTrue(self.run_once())
        (merge,) = self.merges()
        self.assertEqual(merge[2], {"Do": "rebase", "delete_branch_after_merge": True, "head_commit_id": "h1"})
        self.assertEqual(merge[3]["Authorization"], "token tok")
        self.assertIn("When peet approves this change I will merge pull request peet/homelab#131", self.g.said())
        self.assertIn("Merged pull request peet/homelab#131 at commit h1, on peet's approval", self.g.said())
        self.assertIn("start --action=merge:pull-request --targets=peet/homelab#131 trigger=GLPI change 4 approved by peet commit=h1 actor=change-merge",
                      self.recorded())
        self.assertIn("end id-1 --action=merge:pull-request succeeded", self.recorded())
        (comment,) = self.f.to("POST", f"/api/v1/repos/{REPO}/issues/131/comments")
        self.assertIn("change.form.php?id=4", comment[2]["body"])
        self.assertEqual((self.metric("merged_total"), self.metric("approved_waiting")), (1, 0))

    def test_it_merges_once_and_says_so_once(self):
        self.approved_change()
        for _ in range(3):
            self.run_once()
        self.m = self.merger()                    # and after a restart
        self.run_once()
        self.assertEqual(len(self.merges()), 1)
        self.assertEqual(len(self.g.changes[4]["followups"]), 2)

    def test_a_change_nobody_has_approved_only_says_what_an_approval_would_merge(self):
        self.g.add(content=self.listed)
        self.f.add()
        self.run_once()
        self.g.ask()                              # asked, not answered
        self.run_once()
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.assertEqual(len(self.g.changes[4]["followups"]), 1)
        self.assertIn("commit h1, 2 file(s), +3 -1", self.g.said())
        self.assertEqual(self.recorded(), "")

    def test_only_an_approval_asked_of_the_owner_counts(self):
        self.g.add(content=self.listed)
        self.f.add()
        self.g.ask(who=DESK)                      # the desk's account asks itself and says yes
        self.g.ask(kind="Group", who=OWNER)       # a group whose number happens to be the owner's
        self.g.answer_all()
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.g.ask(status=3)
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def test_one_approval_refused_or_still_waiting_stops_it(self):
        for status in (4, 2):
            with self.subTest(status=status):
                self.g.changes.clear()
                self.approved_change()
                self.g.ask(who=DESK, status=status)
                self.run_once()
                self.assertEqual(self.merges(), [])

    def test_a_global_status_alone_is_not_an_approval(self):
        self.g.add(content=self.listed)["global_validation"] = 3
        self.f.add()
        self.run_once()
        self.assertEqual(self.merges(), [])

    def test_the_pull_request_must_name_the_change(self):
        self.approved_change(body="A fix.\n\nChange: https://itsm.example/front/change.form.php?id=41")
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.assertIn("does not name this change", self.g.said())
        self.assertIn("Change: https://itsm.example/front/change.form.php?id=4", self.g.said())
        self.f.pulls[131]["body"] = "A fix.\n\nChange: https://itsm.example/front/change.form.php?id=4\n"
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def test_a_pull_request_it_must_not_merge_is_left_with_the_reason(self):
        cases = [("closed", dict(state="closed")), ("a draft", dict(draft=True)), ("a draft", dict(title="WIP: later")),
                 ("from a fork", dict(head={"ref": "b", "sha": "h1", "repo": {"full_name": "responder-bot/homelab"}})),
                 ("not into the main branch", dict(base={"ref": "other", "sha": "m1", "repo": {"default_branch": "main"}}))]
        for reason, pull in cases:
            with self.subTest(reason=reason, pull=pull):
                self.g.changes.clear()
                self.m.state["changes"].clear()
                self.approved_change()
                self.f.pulls[131].update(pull)
                self.run_once()
                self.assertEqual(self.merges(), [])
                self.assertIn(reason, self.g.said())

    def test_what_a_change_may_list(self):
        other = f"Pull request: https://git.example/{REPO}/pulls/131 Pull request: https://git.example/{REPO}/pulls/132"
        cases = {"more than one pull request": other,
                 "I do not merge in peet/other": "Pull request: https://git.example/peet/other/pulls/1",
                 "I cannot read pull request peet/homelab#999": f"Pull request: https://git.example/{REPO}/pulls/999"}
        for reason, content in cases.items():
            with self.subTest(reason=reason):
                self.g.changes.clear()
                self.m.state["changes"].clear()
                self.approved_change()
                self.g.changes[4]["content"] = content
                self.run_once()
                self.assertEqual(self.merges(), [])
                self.assertIn(reason, self.g.said())

    def test_a_change_that_lists_nothing_it_knows_is_not_touched(self):
        for content in ("<p>Security patching for navidrome</p>", f"Pull request: https://elsewhere.example/{REPO}/pulls/131",
                        f"See https://git.example/{REPO}/pulls/131", f"Pull request: https://git.example/{REPO}/pulls/131/files"):
            self.g.add(number=4, content=content)
            self.f.add()
            self.g.ask()
            self.g.answer_all()
            self.run_once()
            self.assertEqual(self.g.changes[4]["followups"], [])
        self.assertEqual([c for c in self.f.calls], [])

    def test_a_link_glpis_editor_made_is_read(self):
        url = f"https://git.example/{REPO}/pulls/131"
        self.listed = f'<p>Pull request:&nbsp;<a href="{url}" target="_blank">{url}</a></p>'
        self.approved_change()
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def test_a_change_that_is_over_merges_nothing(self):
        for status in (5, 6, 13, 14, 15):
            self.approved_change()
            self.g.changes[4]["status"] = {"id": status}
            self.run_once()
        self.assertEqual(self.merges(), [])

    def test_a_diff_changed_after_the_approval_needs_a_new_approval(self):
        self.approved_change(checks="pending")
        self.run_once()
        self.assertIn("waiting for the checks on commit h1", self.g.said())
        self.f.push(head="h2", text=diff(added="+something else"))
        self.run_once()
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.assertIn("The diff has changed since it was approved, so that approval no longer counts", self.g.said())
        self.assertEqual(self.metric("approved_waiting"), 0)
        self.g.ask(status=3)                      # asked and given again, for the new diff
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h2")

    def test_a_diff_changed_before_the_approval_is_shown_again_and_the_approval_stands(self):
        self.g.add(content=self.listed)
        self.f.add()
        self.g.ask()
        self.run_once()
        self.f.push(head="h2", text=diff(added="+something else"))
        self.run_once()
        self.assertEqual(self.g.said().count("When peet approves"), 2)
        self.g.answer_all()
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h2")

    def test_a_rebase_keeps_the_approval(self):
        self.assertEqual(cm.patch_id(diff(), "h1"), cm.patch_id(diff(blob="abcdef0", at=77), "h2"))
        self.assertNotEqual(cm.patch_id(diff(), "h1"), cm.patch_id(diff(added="+other"), "h1"))
        self.approved_change(checks="pending")
        self.run_once()
        self.f.push(head="h2", text=diff(blob="abcdef0", at=77))
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h2")
        self.assertNotIn("no longer counts", self.g.said())

    def test_a_binary_change_is_tied_to_its_commit(self):
        binary = "diff --git a/i.png b/i.png\nindex 1..2 100644\nBinary files a/i.png and b/i.png differ\n"
        self.assertEqual(cm.patch_id(binary, "h1"), "commit:h1")
        self.assertNotEqual(cm.patch_id(binary, "h1"), cm.patch_id(binary, "h2"))

    def test_behind_main_it_rebases_once_waits_for_the_checks_and_merges(self):
        self.approved_change()
        self.f.main = "m2"                        # main moved after the branch was cut
        self.run_once()
        self.run_once()
        self.assertEqual(len(self.f.to("POST", f"/api/v1/repos/{REPO}/pulls/131/update")), 1)
        self.assertEqual(self.merges(), [])
        self.assertIn("I have rebased pull request peet/homelab#131 onto it", self.g.said())
        self.f.checks["h1r"] = "success"
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h1r")

    def test_a_rebase_forgejo_cannot_do_is_left_for_a_person(self):
        self.approved_change()
        self.f.main, self.f.update_reply = "m2", (409, {"message": "conflict"})
        self.run_once()
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.assertIn("Forgejo could not rebase it", self.g.said())
        self.assertEqual(len(self.f.to("POST", f"/api/v1/repos/{REPO}/pulls/131/update")), 1)

    def test_failed_checks_are_said_and_nothing_is_merged(self):
        self.approved_change(checks="failure")
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.assertIn("the checks failed on commit h1", self.g.said())
        self.assertEqual(self.metric("approved_waiting"), 1)

    def test_a_merge_forgejo_refuses_is_said_once_and_tried_again_less_often(self):
        self.approved_change()
        self.f.merge_reply = (405, {"message": "Please try again later"})
        for _ in range(10):
            self.run_once()
        self.assertEqual(len(self.merges()), 3)   # at once, then 2 and 4 minutes later: not every minute
        self.assertEqual(self.g.said().count("Forgejo refused to merge"), 1)
        self.assertIn("end id-1 --action=merge:pull-request failed", self.recorded())
        self.assertEqual(self.metric("refused_total"), 1)
        self.f.merge_reply = (200, None)
        self.run_once(3600)
        self.assertIn("Merged pull request", self.g.said())

    def test_without_the_action_log_nothing_is_merged(self):
        self.action_log_works(False)
        self.approved_change()
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.action_log_works(True)
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def test_shadow_mode_says_what_it_would_do_and_changes_nothing(self):
        self.m = self.merger(mode="shadow")
        self.approved_change()
        self.run_once()
        self.f.main = "m2"
        self.run_once()
        self.assertEqual([c for c in self.f.calls if c[0] != "GET"], [])
        self.assertIn("Shadow mode: I would merge pull request peet/homelab#131 at commit h1 now", self.g.said())
        self.assertIn("I would rebase it onto main", self.g.said())
        self.assertEqual((self.recorded(), self.metric("live")), ("", 0))

    def test_a_pull_request_someone_merged_by_hand_is_left_alone(self):
        self.approved_change(merged=True, state="closed")
        self.run_once()
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.assertEqual(self.g.said().count("already merged"), 1)

    def test_glpi_or_forgejo_down_is_tried_again_and_shows_in_the_metrics(self):
        self.approved_change()
        self.g.down = True
        self.assertFalse(self.run_once())
        self.g.down, self.f.down = False, True
        self.assertFalse(self.run_once())
        self.assertEqual((self.merges(), self.metric("last_success_timestamp_seconds")), ([], 0))
        self.f.down = False
        self.assertTrue(self.run_once())
        self.assertEqual(len(self.merges()), 1)
        self.assertEqual(self.metric("last_success_timestamp_seconds"), self.now)

    def test_a_merge_glpi_could_not_be_told_of_is_told_later(self):
        self.approved_change()
        real = self.g.answer
        self.g.answer = lambda method, path, body, query: (400, {"title": "no"}) if method == "POST" and "Followup" in path and "Merged" in body["content"] \
            else real(method, path, body, query)
        self.run_once()
        self.assertEqual(len(self.merges()), 1)
        self.assertNotIn("Merged pull request", self.g.said())
        self.g.answer = real
        self.run_once()
        self.assertEqual(len(self.merges()), 1)
        self.assertEqual(self.g.said().count("Merged pull request"), 1)

    def test_one_bad_change_does_not_stop_the_next(self):
        self.g.add(number=3, content=f"Pull request: https://git.example/{REPO}/pulls/130")
        self.f.add(number=130, body="Change: https://itsm.example/front/change.form.php?id=3")
        del self.f.pulls[130]["head"]             # not what Forgejo sends
        self.approved_change()
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def test_text_from_forgejo_is_escaped_on_the_change(self):
        self.g.add(content=self.listed)
        self.f.add(title="<img src=x onerror=y>")
        self.run_once()
        self.assertNotIn("<img", self.g.said())
        self.assertIn("&lt;img", self.g.said())

    def test_the_oldest_approval_still_waiting_is_a_metric(self):
        self.approved_change(checks="pending")
        self.run_once()
        self.run_once(7200)
        self.assertEqual((self.metric("approved_waiting"), self.metric("oldest_approved_seconds")), (1, 7200))


if __name__ == "__main__":
    unittest.main()
