"""Tests for change-merge. Run: python3 -m unittest discover -s servicedesk/tests

GLPI and Forgejo are local HTTP servers, the action log is a script that writes its arguments to a
file, and the clock is moved by hand.
"""
import base64
import datetime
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
FORK = "responder-bot/homelab"   # the one fork whose pull requests may be carried over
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
            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = handle_any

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
        self.create_reply = self.ask_reply = self.edit_reply = None   # a (status, body) GLPI answers with instead
        self.sessions, self.classic_reply = 0, None   # classic sessions open now; a (status, body) to refuse an update with
        self.tickets, self.links, self.refuse_link = {}, [], False   # tickets by number; (change, ticket) pairs tied
        self.refuse_followup = None   # a followup on a change with this text in it is refused

    def ticket(self, number=17, status=2):
        self.tickets[number] = {"id": number, "name": "A request", "status": {"id": status}, "is_deleted": False, "followups": []}
        return self.tickets[number]

    def heard(self, number=17):
        """What a ticket was told."""
        return " | ".join(self.tickets[number]["followups"])

    def add(self, number=4, content=None, status=1, **more):
        self.changes[number] = dict({"id": number, "name": "Update a thing", "is_deleted": False, "global_validation": 1,
                                     "content": content, "status": {"id": status}, "validations": [], "followups": []}, **more)
        return self.changes[number]

    def only(self):
        """The one change there is."""
        (change,) = self.changes.values()
        return change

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

    def classic(self, method, path, body, headers):
        """GLPI's classic API, as far as it is used: a session, one update of a change, the session's end."""
        head = {k.lower(): v for k, v in headers.items()}
        if head.get("app-token") != "app":
            return 400, ["ERROR_WRONG_APP_TOKEN_PARAMETER", "parameter app_token seems wrong"]
        if path == "/initSession":
            if head.get("authorization") != "Basic " + base64.b64encode(b"service-desk:p").decode():
                return 401, ["ERROR_GLPI_LOGIN", "Incorrect username or password"]
            self.sessions += 1
            return 200, {"session_token": "sess"}
        if head.get("session-token") != "sess":
            return 401, ["ERROR_SESSION_TOKEN_INVALID", "session_token seems invalid"]
        if path == "/killSession":
            self.sessions -= 1
            return 200, True
        if path == "/Change_Ticket" and method == "POST":
            if self.refuse_link:
                return 400, ["ERROR_GLPI_ADD", "You don't have permission to perform this action."]
            self.links.append((body["input"]["changes_id"], body["input"]["tickets_id"]))
            return 201, {"id": len(self.links), "message": ""}
        found = re.fullmatch(r"/Change/(\d+)", path)
        if not found or method != "PUT":
            return 404, None
        if self.classic_reply:
            return self.classic_reply
        change = self.changes.get(int(found.group(1)))
        if change is None:
            return 400, ["ERROR_GLPI_UPDATE", "Item not found"]
        change.update(body["input"])
        return 200, [{found.group(1): True, "message": ""}]

    def answer(self, method, path, body, query):
        if path.startswith("/v1/"):
            return self.classic(method, path[3:], body, self.calls[-1][3])
        if path == "/token":
            return 200, {"access_token": "t", "expires_in": 3600}
        ticket = re.fullmatch(r"/Assistance/Ticket/(\d+)(/Timeline/Followup)?", path)
        if ticket:
            t = self.tickets.get(int(ticket.group(1)))
            if t is None:
                return 404, None
            if ticket.group(2):
                t["followups"].append(body["content"])
                return 201, {"id": len(t["followups"])}
            return 200, {k: v for k, v in t.items() if k != "followups"}
        public = lambda c: {k: v for k, v in c.items() if k not in ("validations", "followups")}
        if path == "/Assistance/Change" and method == "GET":
            start = int(dict(urllib.parse.parse_qsl(query)).get("start", 0))
            return 206, [public(c) for c in self.changes.values() if c["status"]["id"] not in (5, 6, 8, 13, 14)][start:]
        if path == "/Assistance/Change" and method == "POST":
            if self.create_reply:
                return self.create_reply
            number = max(self.changes, default=40) + 1
            self.add(number, **body)
            return 201, {"id": number}
        found = re.fullmatch(r"/Assistance/Change/(\d+)(?:/Timeline/(Validation|Followup))?", path)
        if not found or int(found.group(1)) not in self.changes:
            return 404, None
        c = self.changes[int(found.group(1))]
        if not found.group(2):
            if method == "PATCH":
                if self.edit_reply and "content" in body:
                    return self.edit_reply
                c.update({k: v for k, v in body.items() if k != "status"})
                if "status" in body:
                    c["status"] = {"id": body["status"]}
            return 200, public(c)
        if found.group(2) == "Validation" and method == "POST":
            if self.ask_reply:
                return self.ask_reply
            self.ask(c["id"], body["requested_approver_type"], body["requested_approver_id"])
            return 201, {"id": c["validations"][-1]["id"]}
        if found.group(2) == "Validation":
            return 200, [{"type": "Validation", "item": dict(v)} for v in c["validations"]]
        if self.refuse_followup and self.refuse_followup in body["content"]:
            return 400, {"detail": "refused"}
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
        self.merge_reply, self.update_reply, self.edit_reply = (200, None), (200, None), None
        self.merged_as = None      # the commit a merge makes on main, when a rebase gave it another than the head
        self.later = set()         # commits whose history has every merge: a checkout as main is now
        self.branches, self.branch_reply = {}, None   # branches made here by name; a (status, body) to refuse one with
        self.comment_reply = None                      # a (status, body) to refuse a comment with
        self.sandbox, self.dispatch_reply = {}, None   # what the sandbox left on a commit; a (status, body) to refuse a dispatch with
        # The catalogue of standard changes as main has it (None: it is not there), and what each pull request changes.
        self.catalogue = 'never = ["servicedesk/standard-changes.toml", "outside/**", "**/ruby/**", "runbooks/**"]\n' \
                         '[[kind]]\nname = "dashboard"\npaths = ["grafana/dashboards/*.json"]\nmax_files = 1\nmax_lines = 10\nagent = true\n'
        self.files, self.files_reply = {}, None

    def add(self, number=131, body="Change: https://itsm.example/front/change.form.php?id=4", head="h1", checks="success", head_ref="branch", **more):
        self.pulls[number] = dict({"number": number, "title": "glpi-agent: 1.22", "body": body, "state": "open", "merged": False,
                                   "draft": False, "html_url": f"https://git.example/{REPO}/pulls/{number}", "merge_base": self.main,
                                   "additions": 3, "deletions": 1, "changed_files": 2, "user": {"login": "homelab-bot"},
                                   "head": {"ref": head_ref, "sha": head, "repo": {"full_name": REPO}},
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
        path = urllib.parse.unquote(path.removeprefix("/api/v1"))
        if path == f"/repos/{REPO}/branches/main":
            return 200, {"commit": {"id": self.main}}
        if path == f"/repos/{REPO}/branches" and method == "POST":
            if self.branch_reply:
                return self.branch_reply
            self.branches[body["new_branch_name"]] = body["old_ref_name"]
            return 201, {"name": body["new_branch_name"]}
        if path.startswith(f"/repos/{REPO}/branches/"):
            name = path.removeprefix(f"/repos/{REPO}/branches/")
            if name not in self.branches:
                return 404, {"message": "not found"}
            return (204, None) if method == "DELETE" and self.branches.pop(name) else (200, {"commit": {"id": self.branches[name]}})
        if path == f"/repos/{REPO}/pulls" and method == "POST":   # a pull request for a branch made here: the same commit, so the same diff
            sha = self.branches[body["head"]]
            source = next(n for n, p in self.pulls.items() if p["head"]["sha"] == sha)
            number = max(self.pulls) + 1
            self.add(number, body=body["body"], head=sha, checks=self.checks.get(sha, "pending"), title=body["title"],
                     user={"login": "change-bot"}, head_ref=body["head"])
            self.diffs[number] = self.diffs[source]
            return 201, self.pulls[number]
        if path == f"/repos/{REPO}/contents/servicedesk/standard-changes.toml":
            if self.catalogue is None:
                return 404, {"message": "not found"}
            return 200, {"content": base64.b64encode(self.catalogue.encode()).decode(), "encoding": "base64"}
        changed = re.fullmatch(rf"/repos/{REPO}/pulls/(\d+)/files", path)
        if changed:
            return self.files_reply or (200, self.files.get(int(changed.group(1)), [{"filename": "glpi-agent/version", "status": "changed", "additions": 3, "deletions": 1}]))
        if path == f"/repos/{REPO}/actions/workflows/sandbox.yml/dispatches" and method == "POST":
            return self.dispatch_reply or (204, None)
        status = re.fullmatch(rf"/repos/{REPO}/commits/(\w+)/status", path)
        if status:
            sha = status.group(1)
            if sha not in self.sandbox:
                return 200, {"state": self.checks.get(sha, "pending")}
            # As Forgejo answers once a commit has more than one status: the worst of them, and each by its context.
            each = [dict(self.sandbox[sha], context="sandbox / checks")]
            if self.checks.get(sha, "pending") != "pending":
                each.append({"context": "checks / checks (push)", "status": self.checks[sha]})
            states = [x["status"] for x in each]
            worst = "failure" if "failure" in states or "error" in states else "pending" if "pending" in states else "success"
            return 200, {"state": worst, "statuses": each}
        comment = re.fullmatch(rf"/repos/{REPO}/issues/(\d+)/comments", path)
        if comment:
            return self.comment_reply or (201, {"id": 1})
        compare = re.fullmatch(rf"/repos/{REPO}/compare/(\w+)\.\.\.(\w+)", path)
        if compare:   # what the second has that the first lacks
            if compare.group(1) == "unknown":
                return 404, {"message": "not found"}
            return 200, {"total_commits": 0 if compare.group(1) in self.later | {compare.group(2)} else 1, "commits": []}
        if path == f"/repos/{REPO}/pulls":
            asked = dict(urllib.parse.parse_qsl(query))
            return 200, [p for p in self.pulls.values() if p["state"] == asked["state"]] if asked.get("page", "1") == "1" else []
        found = re.fullmatch(rf"/repos/{REPO}/pulls/(\d+)(\.diff|/merge|/update)?", path)
        if not found or int(found.group(1)) not in self.pulls:
            return 404, {"message": "not found"}
        number, tail = int(found.group(1)), found.group(2)
        p = self.pulls[number]
        if method == "PATCH":
            if self.edit_reply:
                return self.edit_reply
            p.update(body)
            return 201, p
        if tail == ".diff":
            return 200, self.diffs[number]
        if tail == "/update":
            if self.update_reply[0] == 200:   # a rebase: a new commit on main's tip, the same change
                p["merge_base"] = self.main
                self.push(number, head=p["head"]["sha"] + "r", text=diff(blob="9999999", at=40), checks="pending")
            return self.update_reply
        if tail == "/merge":
            if self.merge_reply[0] == 200:
                p.update(merged=True, state="closed", merge_commit_sha=self.merged_as or p["head"]["sha"])
            return self.merge_reply
        return 200, p


class Loki(Web):
    """The action log as Loki answers for it: the entries whose line has the text asked for, with the
    host that shipped each as the stream's label."""

    def __init__(self):
        super().__init__()
        self.entries = []

    def say(self, host, **entry):
        self.entries.append((host, entry))

    def answer(self, method, path, body, query):
        if path != "/loki/api/v1/query_range":
            return 404, None
        asked = dict(urllib.parse.parse_qsl(query))
        text = re.search(r'\|= "([^"]*)"', asked["query"]).group(1)
        assert asked["query"].startswith('{identifier="homelab-action"}') and int(asked["start"]) < int(asked["end"])
        return 200, {"status": "success", "data": {"resultType": "streams", "result": [
            {"stream": {"host": host, "identifier": "homelab-action"}, "values": [[str(n), json.dumps(entry)]]}
            for n, (host, entry) in enumerate(self.entries, 1) if text in json.dumps(entry)]}}


class Base(unittest.TestCase):
    listed = f"<p>Update the agent.</p><p>Pull request: https://git.example/{REPO}/pulls/131</p>"
    follows = False   # whether there is an action log to follow a merged change in

    def setUp(self):
        self.g, self.f = Glpi(), Forgejo()
        self.loki = Loki() if self.follows else None
        self.dir = tempfile.TemporaryDirectory()
        self.now = 1_800_000_000.0
        self.mono, self.pauses = 0.0, []   # the clock that only runs forward, and each time the program waited on it
        self.actions = os.path.join(self.dir.name, "actions")
        self.log = os.path.join(self.dir.name, "action-log")
        self.action_log_works(True)
        self.addCleanup(self.close)
        self.m = self.merger()

    def close(self):
        self.g.stop()
        self.f.stop()
        if self.loki:
            self.loki.stop()
        self.dir.cleanup()

    def action_log_works(self, works):
        with open(self.log, "w") as f:
            f.write(f'#!/bin/sh\necho "$* trigger=$ACTION_TRIGGER commit=$ACTION_COMMIT actor=$ACTION_ACTOR" >> {self.actions}\necho id-1\n'
                    if works else "#!/bin/sh\necho no journal >&2\nexit 1\n")
        os.chmod(self.log, stat.S_IRWXU)

    classic = False   # whether glpi.json names GLPI's classic API
    forks, promote = (), "live"   # the forks whose pull requests are carried over on approval, and whether they are
    sandbox = ""                  # whether a fork's commit is checked in the sandbox before the owner is asked
    advice = None                 # where the agent is asked for advice on a pull request it did not write

    def merger(self, mode="live"):
        more = {"classic_url": self.g.url + "/v1", "classic_app_token": "app"} if self.classic else {}
        return cm.Merger({"glpi": dict({"url": self.g.url, "client_id": "c", "client_secret": "s", "username": "service-desk",
                                        "password": "p", "users": {"peet": OWNER}}, **more),
                          "forgejo_url": "https://git.example", "forgejo_token": "tok", "repos": [REPO], "mode": mode,
                          "forks": list(self.forks), "promote": self.promote, "sandbox": self.sandbox, "advice": self.advice,
                          "change_url": "https://itsm.example/front/change.form.php?id={id}",
                          "loki_url": self.loki.url if self.loki else "",
                          "state": os.path.join(self.dir.name, "state.json"), "prom": os.path.join(self.dir.name, "m.prom"),
                          "action_log": self.log, "monotonic": lambda: self.mono, "pause": self.pauses.append}, clock=lambda: self.now)

    def run_once(self, seconds=60):
        self.now += seconds
        self.mono += seconds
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


class Wired(Base):
    def setUp(self):
        super().setUp()
        cm.http = lambda method, url, *a, **kw: _real_http(method, url.replace("https://git.example", self.f.url), *a, **kw)
        self.addCleanup(lambda: setattr(cm, "http", _real_http))


class Merging(Wired):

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

    def test_a_push_between_the_approval_and_the_next_look_spends_the_approval(self):
        self.g.add(content=self.listed)
        self.f.add()
        self.run_once()                           # it says what an approval covers
        self.g.ask()
        self.g.answer_all()
        self.f.push(131, head="h2", text=diff(added="+something nobody approved"))
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.assertIn("The diff has changed since it was approved, so that approval no longer counts. Ask for approval again.", self.g.said())
        self.g.ask()
        self.g.answer_all()
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h2")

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
        cases = [("closed without being merged, so I have cancelled this change", dict(state="closed")), ("a draft", dict(draft=True)), ("a draft", dict(title="WIP: later")),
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
        # Forgejo is asked for its pull requests and nothing more: none is read, and nothing is written
        self.assertEqual({(c[0], c[1]) for c in self.f.calls},     # the pull requests, and the catalogue, which is read every pass
                         {("GET", f"/api/v1/repos/{REPO}/pulls"), ("GET", f"/api/v1/repos/{REPO}/contents/servicedesk/standard-changes.toml")})
        self.assertEqual(list(self.g.changes), [4])

    def test_a_link_glpis_editor_made_is_read(self):
        url = f"https://git.example/{REPO}/pulls/131"
        self.listed = f'<p>Pull request:&nbsp;<a href="{url}" target="_blank">{url}</a></p>'
        self.approved_change()
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def test_a_change_that_is_over_merges_nothing(self):
        for status in (5, 6, 8, 13, 14):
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

    def test_a_pull_request_someone_merged_by_hand_puts_its_change_in_review(self):
        self.approved_change(merged=True, state="closed", merged_by={"login": "peet"})
        self.run_once()
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.assertEqual(self.g.said().count("was merged in Forgejo by peet, not on an approval here"), 1)
        self.assertEqual(self.g.changes[4]["status"], {"id": 8})

    def test_a_change_that_only_lists_a_merged_or_closed_pull_request_is_told_and_left(self):
        for pull, said in ((dict(merged=True, state="closed"), "does not name this change, so I leave the change as it is"),
                           (dict(state="closed"), "is closed, so I will not merge it")):
            with self.subTest(pull=pull):
                self.g.changes.clear()
                self.m.state["changes"].clear()
                self.approved_change(body="No change named.", **pull)
                self.run_once()
                self.assertIn(said, self.g.said())
                self.assertEqual(self.g.changes[4]["status"], {"id": 1})

    def test_a_merge_on_approval_puts_the_change_in_review(self):
        self.approved_change()
        self.run_once()
        self.assertIn("This change is now in review, for you to close", self.g.said())
        self.assertEqual(self.g.changes[4]["status"], {"id": 8})

    def test_a_status_glpi_refuses_does_not_undo_the_merge_or_repeat_it(self):
        self.approved_change()
        real = self.g.answer
        self.g.answer = lambda method, path, body, query: (400, {"title": "no"}) if method == "PATCH" else real(method, path, body, query)
        for _ in range(3):
            self.run_once()
        self.assertEqual(len(self.merges()), 1)
        self.assertEqual(self.g.said().count("Merged pull request"), 1)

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


class Recording(Wired):
    """Every pull request has a change: one that names none is given one."""

    link = "Change: https://itsm.example/front/change.form.php?id=41"

    def opened(self):
        return self.g.to("POST", "/Assistance/Change")

    def asked(self):
        return self.g.to("POST", "/Assistance/Change/41/Timeline/Validation")

    def test_a_pull_request_with_no_change_is_given_one_and_the_owner_is_asked(self):
        self.f.add(body="Fix a thing.\n\n🤖 Generated")
        self.run_once()
        change = self.g.only()
        self.assertEqual(change["name"], "glpi-agent: 1.22 (peet/homelab#131)")
        self.assertIn(f"Pull request: https://git.example/{REPO}/pulls/131</p>", change["content"])
        self.assertIn("opened by homelab-bot from branch branch", change["content"])
        self.assertIn("A normal change: it waits for peet's approval here", change["content"])
        self.assertNotIn("category", change)
        self.assertEqual(self.f.pulls[131]["body"], f"Fix a thing.\n\n🤖 Generated\n\n{self.link}\n")
        self.assertEqual((self.metric("changes_opened_total"), self.metric("pulls_without_change")), (1, 0))
        self.run_once()                           # GLPI now lists it: what an approval merges, and the request
        self.assertIn("When peet approves this change I will merge pull request peet/homelab#131", self.g.said(41))
        (ask,) = self.asked()
        self.assertEqual((ask[2]["requested_approver_type"], ask[2]["requested_approver_id"]), ("User", OWNER))
        self.assertEqual(self.merges(), [])

    def test_the_request_is_made_in_a_later_second_than_the_last_word_on_the_change(self):
        """GLPI orders a change's timeline by the second, and within one second by each record's own number,
        so a request made in the second of a followup stands above it, as on change 57."""
        self.f.add(body="")
        self.run_once()
        self.assertEqual(self.pauses, [])
        self.run_once()                                   # what an approval merges is said, and then the request
        self.assertEqual((len(self.asked()), self.pauses), (1, [cm.ASK_AFTER]))
        s, pull = self.m.state["changes"]["41"], self.f.pulls[131]
        self.m.wrote[41] = self.mono - 1.0                # a second has gone by since: the rest of it is waited for
        self.m.ask(41, s, pull, "peet/homelab#131")
        self.assertEqual(self.pauses, [cm.ASK_AFTER, cm.ASK_AFTER - 1.0])
        self.m.wrote[41] = self.mono - 5.0                # long ago, and then not at all: nothing to wait for
        self.m.ask(41, s, pull, "peet/homelab#131")
        self.m.ask(41, s, pull, "peet/homelab#131")
        self.assertEqual(len(self.pauses), 2)
        self.assertGreater(cm.ASK_AFTER, 1)               # more than a second, whatever fraction the first fell in

    def test_its_approval_merges_the_pull_request_and_the_change_goes_to_review(self):
        self.f.add(body="")
        self.run_once()
        self.assertEqual(self.f.pulls[131]["body"], self.link + "\n")
        self.run_once()
        self.run_once()
        self.assertEqual(self.merges(), [])
        self.g.answer_all(41)
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h1")
        self.assertIn("trigger=GLPI change 41 approved by peet", self.recorded())
        self.assertEqual(self.g.changes[41]["status"], {"id": 8})

    def test_a_change_that_waits_for_the_owner_is_a_metric_until_it_is_answered(self):
        self.f.add(body="")
        self.run_once()
        self.assertEqual(self.metric("awaiting_approval"), 0)
        self.run_once()                           # asked
        self.run_once(3600)
        self.assertEqual((self.metric("awaiting_approval"), self.metric("oldest_awaiting_seconds")), (1, 3600))
        self.g.answer_all(41)
        self.run_once()
        self.assertEqual((self.metric("awaiting_approval"), self.metric("oldest_awaiting_seconds")), (0, 0))

    def test_how_long_the_owner_took_is_counted_once_when_they_approve(self):
        self.f.add(body="")
        self.run_once()
        self.run_once()                           # asked
        self.assertEqual((self.metric("approvals_total"), self.metric("approval_seconds_total")), (0, 0))
        self.run_once(3600)
        self.g.answer_all(41)
        self.run_once()
        self.run_once(600)                        # however often it is looked at afterwards
        self.assertEqual((self.metric("approvals_total"), self.metric("approval_seconds_total")), (1, 3660))

    def test_it_is_given_one_change_and_asked_once_however_often_it_is_looked_at(self):
        self.f.add(body=None)
        for _ in range(3):
            self.run_once()
        self.m = self.merger()                    # and after a restart
        for _ in range(3):
            self.run_once()
        self.assertEqual((len(self.opened()), len(self.asked())), (1, 1))
        self.assertEqual(len(self.g.changes[41]["followups"]), 1)

    def test_a_standard_change_asks_nobody_and_closes_when_whoever_opened_it_merges(self):
        self.m.cfg["glpi"]["pull_category"] = 27
        self.f.add(body="Bump a version.\n\nChange type: standard\n")
        self.run_once()
        self.run_once()
        change = self.g.only()
        self.assertEqual(change["category"], 27)
        self.assertIn("A standard change: the owner approved this kind beforehand, so no approval is asked", change["content"])
        self.assertIn("This is a standard change, so I ask nobody", self.g.said(41))
        self.assertEqual(self.asked(), [])
        self.f.pulls[131].update(merged=True, state="closed", merged_by={"login": "homelab-bot"})
        self.run_once()
        self.assertEqual((self.merges(), change["status"]), ([], {"id": 6}))
        self.assertIn("was merged in Forgejo by homelab-bot, as a standard change", self.g.said(41))
        self.run_once()
        self.assertEqual((len(self.opened()), len(change["followups"])), (1, 2))

    def test_a_standard_change_the_owner_approves_anyway_is_merged(self):
        self.f.add(body="Change type: Standard")
        self.run_once()
        self.run_once()
        self.g.ask(41, status=3)
        self.run_once()
        self.assertEqual(len(self.merges()), 1)
        self.assertEqual(self.g.changes[41]["status"], {"id": 6})

    def test_a_normal_change_merged_in_forgejo_goes_to_review(self):
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.f.pulls[131].update(merged=True, state="closed", merged_by={"login": "peet"})
        self.run_once()
        self.assertIn("was merged in Forgejo by peet, not on an approval here", self.g.said(41))
        self.assertEqual((self.merges(), self.g.changes[41]["status"]), ([], {"id": 8}))

    def test_a_pull_request_closed_unmerged_cancels_its_change(self):
        self.f.add(body="")
        self.run_once()
        self.f.pulls[131]["state"] = "closed"
        self.run_once()
        self.run_once()
        self.assertEqual(self.g.said(41).count("closed without being merged, so I have cancelled this change"), 1)
        self.assertEqual(self.g.changes[41]["status"], {"id": 14})
        self.assertEqual((len(self.opened()), self.metric("pulls_without_change")), (1, 0))

    def test_one_merged_before_it_was_recorded_still_gets_a_change(self):
        def when(offset):
            return datetime.datetime.fromtimestamp(self.now + offset, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.f.add(number=120, body="Long ago.", merged=True, state="closed", closed_at=when(-86400))
        self.f.add(body="Quick.\n\nChange type: standard", merged=True, state="closed", closed_at=when(30), merged_by={"login": "homelab-bot"})
        self.run_once()
        change = self.g.only()
        self.assertIn("pulls/131</p>", change["content"])
        self.assertIn("It was merged before this change was opened", change["content"])
        self.assertIn(self.link, self.f.pulls[131]["body"])
        self.assertEqual(self.f.pulls[120]["body"], "Long ago.")
        self.run_once()
        self.run_once()
        self.assertEqual((len(self.opened()), change["status"], self.asked()), (1, {"id": 6}, []))

    def test_a_description_forgejo_will_not_take_is_tried_again_without_a_second_change(self):
        self.f.add(body="")
        self.f.edit_reply = (403, {"message": "no"})
        self.run_once()
        self.run_once()
        self.assertEqual((len(self.opened()), self.metric("pulls_without_change")), (1, 1))
        self.assertIn("does not name this change", self.g.said(41))
        self.assertEqual(self.asked(), [])
        self.f.edit_reply = None
        self.run_once()
        self.run_once()
        self.assertEqual((len(self.opened()), len(self.asked()), self.metric("pulls_without_change")), (1, 1, 0))

    def test_glpi_down_opens_nothing_and_then_one(self):
        self.f.add(body="")
        self.g.down = True
        self.assertFalse(self.run_once())
        self.g.down = False
        self.g.create_reply = (400, {"title": "no"})
        self.assertTrue(self.run_once())
        self.assertEqual((self.g.changes, self.f.pulls[131]["body"], self.metric("pulls_without_change")), ({}, "", 1))
        self.g.create_reply = None
        self.run_once()
        self.run_once()
        self.assertEqual((len(self.g.changes), self.metric("pulls_without_change")), (1, 0))

    def test_a_pull_request_naming_a_change_that_does_not_list_it_is_counted_and_left(self):
        self.f.add(body="Change: https://itsm.example/front/change.form.php?id=3")
        self.g.add(number=3, content="<p>Something else</p>")
        self.run_once()
        self.assertEqual((self.opened(), self.metric("pulls_without_change")), ([], 1))
        self.assertEqual(self.f.to("PATCH", f"/api/v1/repos/{REPO}/pulls/131"), [])

    def test_a_pull_request_whose_change_was_refused_is_counted(self):
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.assertEqual(self.metric("pulls_without_change"), 0)
        self.g.changes[41]["status"] = {"id": 13}
        self.run_once()
        self.assertEqual((len(self.opened()), self.metric("pulls_without_change")), (1, 1))

    def test_a_change_cancelled_before_the_pull_request_named_it_is_replaced(self):
        self.f.add(body="")
        self.f.edit_reply = (403, {"message": "no"})
        self.run_once()
        self.g.changes[41]["status"] = {"id": 14}
        self.f.edit_reply = None
        self.run_once()
        self.assertEqual(len(self.opened()), 2)
        self.assertIn("id=42", self.f.pulls[131]["body"])
        self.run_once()
        self.assertEqual(len(self.opened()), 2)

    def test_a_diff_changed_after_its_approval_is_asked_about_again(self):
        self.f.add(body="", checks="pending")
        self.run_once()
        self.run_once()
        self.g.answer_all(41)
        self.run_once()
        self.f.push(head="h2", text=diff(added="+something else"))
        self.run_once()
        self.assertIn("that approval no longer counts, and I am asking again", self.g.said(41))
        self.assertEqual((len(self.asked()), self.merges()), (2, []))
        self.g.answer_all(41)
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h2")

    def test_an_approval_glpi_will_not_take_is_said_once(self):
        self.f.add(body="")
        self.g.ask_reply = (400, {"title": "no"})
        for _ in range(3):
            self.run_once()
        self.assertEqual(self.g.said(41).count("I could not ask peet for approval (HTTP 400)"), 1)
        self.assertEqual(len(self.asked()), 1)

    def test_a_draft_gets_a_change_and_nobody_is_asked_until_it_is_ready(self):
        self.f.add(body="", draft=True)
        self.run_once()
        self.run_once()
        self.assertIn("is a draft", self.g.said(41))
        self.assertEqual(self.asked(), [])
        self.f.pulls[131]["draft"] = False
        self.run_once()
        self.assertEqual(len(self.asked()), 1)

    def test_text_from_the_pull_request_cannot_list_a_second_one_or_bring_markup(self):
        forged = f"Pull request: https://git.example/{REPO}/pulls/999 <img src=x>"
        self.f.add(body="", title=forged, user={"login": forged})
        self.f.pulls[131]["head"]["ref"] = forged
        self.run_once()
        change = self.g.only()
        self.assertEqual(self.m.listed_by(change), {(REPO, 131)})
        self.assertNotIn("<img", change["content"])
        self.run_once()
        self.assertIn("When peet approves this change I will merge pull request peet/homelab#131", self.g.said(41))

    def test_shadow_mode_opens_no_change_and_writes_nothing(self):
        self.m = self.merger(mode="shadow")
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.assertEqual((self.g.changes, self.f.pulls[131]["body"]), ({}, ""))
        self.assertEqual([c for c in self.f.calls if c[0] != "GET"], [])
        self.assertEqual(self.metric("pulls_without_change"), 1)

    def test_more_changes_than_one_page_are_all_read(self):
        old = cm.PAGE
        cm.PAGE = 2
        self.addCleanup(lambda: setattr(cm, "PAGE", old))
        for number in (1, 2, 3):
            self.g.add(number=number, content="<p>Other work</p>")
        self.approved_change()
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def test_a_repository_forgejo_will_not_list_counts_as_not_reached(self):
        real = self.f.answer
        self.f.answer = lambda method, path, body, query: (401, {"message": "token"}) if path.endswith("/pulls") else real(method, path, body, query)
        self.assertFalse(self.run_once())


class Plans(Wired):
    """A change this program opens has its plans filled, through GLPI's classic API."""

    classic = True

    def puts(self, number=41):
        return self.g.to("PUT", f"/v1/Change/{number}")

    def test_a_normal_change_says_how_it_lands_the_way_back_and_what_to_check(self):
        self.f.add(body="")
        self.run_once()
        change = self.g.only()
        self.assertTrue(change["rolloutplancontent"].startswith("<ol><li>peet approves this change."))
        self.assertIn("change-merge merges pull request peet/homelab#131 by rebase", change["rolloutplancontent"])
        self.assertIn("The Forgejo runner on talos applies what the merge changed", change["rolloutplancontent"])
        self.assertIn("Revert the merge in a new pull request", change["backoutplancontent"])
        self.assertIn("<p><b>Before the merge</b></p><ul><li>Its checks have passed", change["checklistcontent"])
        self.assertIn("peet has approved this change", change["checklistcontent"])
        self.assertIn("<p><b>After</b></p><ul><li>The runner's run on main has passed.", change["checklistcontent"])
        self.assertIn(f"Pull request: https://git.example/{REPO}/pulls/131</p>", change["content"])   # the description is not touched
        self.run_once()
        self.run_once()
        self.assertEqual((len(self.puts()), self.g.sessions, self.metric("plans_unwritten_total")), (1, 0, 0))   # once, and no session left open

    def test_a_standard_change_names_no_approval(self):
        self.f.add(body="Change type: standard")
        self.run_once()
        change = self.g.only()
        self.assertTrue(change["rolloutplancontent"].startswith("<ol><li>Whoever opened pull request peet/homelab#131 merges it by rebase"))
        self.assertNotIn("approve", change["checklistcontent"])
        self.assertIn("Before the merge", change["checklistcontent"])

    def test_one_merged_before_it_was_recorded_says_so_and_keeps_what_follows_a_merge(self):
        when = datetime.datetime.fromtimestamp(self.now + 30, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.f.add(body="Quick.\n\nChange type: standard", merged=True, state="closed", closed_at=when, merged_by={"login": "homelab-bot"})
        self.run_once()
        change = self.g.only()
        self.assertIn("was merged in Forgejo before this change was opened", change["rolloutplancontent"])
        self.assertNotIn("Before the merge", change["checklistcontent"])
        self.assertIn("Revert the merge", change["backoutplancontent"])

    def test_one_closed_unmerged_before_it_was_recorded_gets_no_plans(self):
        when = datetime.datetime.fromtimestamp(self.now + 30, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.f.add(body="", state="closed", closed_at=when)
        self.run_once()
        self.assertNotIn("rolloutplancontent", self.g.only())
        self.assertEqual(self.puts(), [])

    def test_plans_glpi_will_not_take_are_tried_again_and_counted_once(self):
        self.g.classic_reply = (400, ["ERROR_GLPI_UPDATE", "no"])
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.run_once()
        self.assertNotIn("rolloutplancontent", self.g.only())
        self.assertEqual((len(self.puts()), self.g.sessions, self.metric("plans_unwritten_total")), (3, 0, 1))
        self.assertIn("When peet approves this change", self.g.said(41))   # the rest went on as ever
        self.assertEqual(len(self.g.to("POST", "/Assistance/Change/41/Timeline/Validation")), 1)
        self.g.classic_reply = None
        self.run_once()
        self.run_once()
        self.assertIn("rolloutplancontent", self.g.only())
        self.assertEqual((len(self.puts()), self.metric("plans_unwritten_total")), (4, 1))

    def test_a_wrong_app_token_or_no_classic_api_at_all_stops_nothing(self):
        self.m.classic.app = "wrong"
        self.f.add(body="")
        self.assertTrue(self.run_once())
        self.assertEqual((self.puts(), self.g.sessions), ([], 0))
        self.m.classic.url = "http://127.0.0.1:1/v1"   # nothing listens there
        self.assertTrue(self.run_once())
        self.assertNotIn("rolloutplancontent", self.g.only())
        self.assertIn("When peet approves this change", self.g.said(41))

    def test_a_change_written_by_hand_keeps_its_own_plans(self):
        self.approved_change()
        self.run_once()
        self.assertEqual(self.puts(4), [])
        self.assertEqual(len(self.merges()), 1)

    def test_the_login_is_the_desks_own_with_the_app_token(self):
        self.f.add(body="")
        self.run_once()
        (first,) = self.g.to("GET", "/v1/initSession")
        head = {k.lower(): v for k, v in first[3].items()}
        self.assertEqual((head["app-token"], head["authorization"]), ("app", "Basic " + base64.b64encode(b"service-desk:p").decode()))
        (put,) = self.puts()
        self.assertEqual(sorted(put[2]["input"]), ["backoutplancontent", "checklistcontent", "rolloutplancontent"])


class Described(Wired):
    """A pull request's description can carry the plan, under headings of its own."""

    classic = True
    body = ("Move the thing.\n\n## Impact\nGrafana restarts, a minute.\n\n## Rollout\n1. Merge.\n2. The runner applies <monitoring>.\n\n"
            "## Backout\nRevert it.\n\n## Checklist\n- [ ] Dashboards load\n- The alert is quiet\n\n## Notes\nNot a plan.\n")

    def test_its_sections_come_first_in_the_changes_own_fields(self):
        self.f.add(body=self.body)
        self.run_once()
        change = self.g.only()
        self.assertEqual(change["impactcontent"], "<p>Grafana restarts, a minute.</p>")
        self.assertTrue(change["rolloutplancontent"].startswith(
            "<ul><li>Merge.</li><li>The runner applies &lt;monitoring&gt;.</li></ul><p><b>How it lands</b></p><ol><li>peet approves"))
        self.assertTrue(change["backoutplancontent"].startswith("<p>Revert it.</p><p><b>In any case</b></p><p>Revert the merge"))
        self.assertTrue(change["checklistcontent"].startswith(
            "<ul><li>Dashboards load</li><li>The alert is quiet</li></ul><p><b>Before the merge</b></p>"))
        self.assertNotIn("Not a plan", "".join(str(v) for v in change.values()))

    def test_the_lines_this_program_reads_are_no_part_of_a_plan(self):
        self.f.add(body="## Checklist\n- Works\nTicket: 17\nChange type: standard\n")
        self.run_once()                           # the Change line is written under the last heading
        self.f.pulls[131]["title"] = "another title, same plan"
        self.run_once()
        change = self.g.only()
        self.assertTrue(change["checklistcontent"].startswith("<ul><li>Works</li></ul><p><b>Before the merge</b></p>"))
        self.assertNotIn("Ticket", change["checklistcontent"])
        self.assertNotIn("change.form.php", change["checklistcontent"])
        self.assertEqual(len(self.g.to("PUT", "/v1/Change/41")), 1)

    def test_the_attribution_under_the_last_heading_is_no_part_of_it(self):
        self.f.add(body="## Checklist\n- Works\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)\n")
        self.run_once()
        self.assertTrue(self.g.only()["checklistcontent"].startswith("<ul><li>Works</li></ul><p><b>Before the merge</b></p>"))
        self.assertNotIn("Generated", self.g.only()["checklistcontent"])

    def test_a_description_edited_later_rewrites_the_plans_once(self):
        self.f.add(body="")
        self.run_once()
        self.assertNotIn("impactcontent", self.g.only())
        self.f.pulls[131]["body"] += "\n## Impact\nNone to speak of.\n"
        for _ in range(3):
            self.run_once()
        self.assertEqual(self.g.only()["impactcontent"], "<p>None to speak of.</p>")
        self.assertEqual(len(self.g.to("PUT", "/v1/Change/41")), 2)


class Carrying(Wired):
    """A pull request from a fork it knows is carried over to the repository on the owner's approval
    of its diff, and only then do the checks run on it."""

    forks = (FORK,)
    link = "Change: https://itsm.example/front/change.form.php?id=41"

    def fork_pull(self, body="The agent's change.\n\nTicket: 17\n", fork=FORK, **more):
        self.g.ticket()
        p = self.f.add(body=body, checks="pending", user={"login": "responder-bot"}, **more)
        p["head"] = {"ref": "fix/Backup severity", "sha": "h1", "repo": {"full_name": fork}}
        return p

    def recorded_and_asked(self, **pull):
        self.fork_pull(**pull)
        self.run_once()
        self.run_once()

    def asked(self):
        return self.g.to("POST", "/Assistance/Change/41/Timeline/Validation")

    def branches(self):
        return self.f.to("POST", f"/api/v1/repos/{REPO}/branches")

    def merges(self, number=132):
        return self.f.to("POST", f"/api/v1/repos/{REPO}/pulls/{number}/merge")

    def test_its_change_asks_the_owner_in_its_own_words_and_nothing_is_pushed(self):
        self.recorded_and_asked()
        change = self.g.changes[41]
        self.assertIn("It comes from responder-bot/homelab, a fork, where no checks have run", change["content"])
        self.assertIn("I will push its commit to peet/homelab as a branch, where the checks run on talos for the first time", self.g.said(41))
        self.assertIn("Read the diff before approving", self.g.said(41))
        (ask,) = self.asked()
        self.assertEqual((ask[2]["requested_approver_type"], ask[2]["requested_approver_id"]), ("User", OWNER))
        self.assertIn("nothing has checked it yet", ask[2]["submission_comment"])
        for _ in range(3):
            self.run_once()
        self.assertEqual((self.branches(), len(self.asked()), self.recorded()), ([], 1, ""))

    def test_the_approval_carries_it_over_and_its_checks_then_decide(self):
        self.recorded_and_asked()
        self.g.answer_all(41)
        self.run_once()
        (made,) = self.branches()
        self.assertEqual(made[2], {"new_branch_name": "agent/131-fix-backup-severity", "old_ref_name": "h1"})
        new = self.f.pulls[132]
        self.assertEqual((new["head"]["ref"], new["head"]["sha"], new["title"]), ("agent/131-fix-backup-severity", "h1", "glpi-agent: 1.22"))
        self.assertIn(self.link, new["body"])
        self.assertIn("Ticket: 17", new["body"])
        self.assertIn("Carried over from pull request #131 of responder-bot/homelab, on peet's approval of change 41.", new["body"])
        change = self.g.changes[41]
        self.assertIn(f"Pull request: https://git.example/{REPO}/pulls/132</p>", change["content"])
        self.assertNotIn("pulls/131<", change["content"])
        self.assertEqual(change["name"], "glpi-agent: 1.22 (peet/homelab#132)")
        self.assertIn("Carried over from pull request peet/homelab#131 of responder-bot/homelab on peet's approval: commit h1", change["content"])
        self.assertEqual(self.f.pulls[131]["state"], "closed")
        self.assertIn("start --action=promote:pull-request --targets=peet/homelab#131 trigger=GLPI change 41 approved by peet commit=h1", self.recorded())
        self.assertIn("--action=promote:pull-request succeeded --detail=change 41, peet/homelab#132", self.recorded())
        self.assertIn("opened pull request peet/homelab#132 for it", self.g.said(41))
        self.assertIn("its pull request is now peet/homelab#132", self.g.heard())
        self.assertEqual((self.metric("promoted_total"), self.metric("promotes")), (1, 1))
        self.run_once()                           # the checks have not passed yet
        self.assertEqual(self.merges(), [])
        self.assertEqual(change["status"], {"id": 1})
        self.f.checks["h1"] = "success"
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h1")
        self.assertEqual(change["status"], {"id": 8})
        self.assertEqual((len(self.branches()), len(self.asked()), self.merges(131)), (1, 1, []))

    def test_an_approval_that_is_waiting_pushes_nothing(self):
        self.recorded_and_asked()
        self.run_once()
        self.assertEqual((self.branches(), self.f.pulls[131]["state"], list(self.f.pulls)), ([], "open", [131]))

    def refuse(self, why="<p>Only the OVH ones.</p>"):
        self.recorded_and_asked()
        self.g.changes[41]["validations"][-1]["approval_comment"] = why
        self.g.answer_all(41, status=4)
        self.run_once()

    def closes(self, number=131):
        return [c for c in self.f.to("PATCH", f"/api/v1/repos/{REPO}/pulls/{number}") if c[2] == {"state": "closed"}]

    def test_a_refusal_closes_the_forks_pull_request_and_ends_the_change_with_the_owners_words(self):
        self.refuse()
        change = self.g.changes[41]
        self.assertEqual((self.branches(), self.f.pulls[131]["state"], list(self.f.pulls), change["status"]), ([], "closed", [131], {"id": 13}))
        self.assertIn("peet refused this change: “Only the OVH ones.”. Nothing was pushed or merged, and I have closed pull request peet/homelab#131.", self.g.said(41))
        self.assertIn("The service desk reads these words: the agent writes the change again while it has runs left for the ticket, unless they take the request back.", self.g.said(41))
        self.assertIn("Change 41 was refused by peet: “Only the OVH ones.”. Nothing was merged, and pull request peet/homelab#131 is closed.", self.g.heard())
        (comment,) = self.f.to("POST", f"/api/v1/repos/{REPO}/issues/131/comments")
        self.assertIn("Refused by peet on change 41: “Only the OVH ones.”", comment[2]["body"])
        self.assertEqual((self.metric("turned_down_total"), self.recorded()), (1, ""))
        for _ in range(3):
            self.run_once()
        self.assertEqual((len(self.closes()), self.metric("turned_down_total"), self.g.heard().count("was refused")), (1, 1, 1))

    def test_a_refusal_with_no_reason_says_so(self):
        self.refuse(why="")
        self.assertEqual((self.f.pulls[131]["state"], self.g.changes[41]["status"]), ("closed", {"id": 13}))
        self.assertIn("peet refused this change, with no reason given.", self.g.said(41))
        self.assertNotIn("The service desk reads these words", self.g.said(41))
        self.assertIn("was refused by peet, with no reason given.", self.g.heard())

    def test_a_refusal_by_someone_else_or_of_a_spent_approval_closes_nothing(self):
        self.recorded_and_asked()
        self.g.ask(41, who=99, status=4)                  # not the owner's to refuse
        self.run_once()
        self.assertEqual((self.f.pulls[131]["state"], self.g.changes[41]["status"]), ("open", {"id": 1}))

    def test_a_comment_forgejo_refuses_does_not_keep_a_refused_pull_request_open(self):
        self.f.comment_reply = (403, {"message": "token does not have at least one of required scope(s): [write:issue]"})
        self.refuse()
        self.assertEqual((self.f.pulls[131]["state"], self.g.changes[41]["status"]), ("closed", {"id": 13}))

    def test_a_push_to_the_fork_after_the_approval_spends_it(self):
        self.recorded_and_asked()
        self.g.answer_all(41)
        self.f.push(131, head="h2", text=diff(added="+something else"), checks="pending")
        self.run_once()
        self.assertEqual(self.branches(), [])
        self.assertIn("that approval no longer counts, and I am asking again", self.g.said(41))
        self.run_once()
        self.assertEqual((self.branches(), len(self.asked())), ([], 2))

    def test_failed_checks_take_it_back_and_the_change_is_cancelled(self):
        self.recorded_and_asked()
        self.g.answer_all(41)
        self.run_once()
        self.f.checks["h1"] = "failure"
        self.run_once()
        self.assertEqual((self.f.pulls[132]["state"], self.f.branches, self.merges()), ("closed", {}, []))
        self.assertIn("The checks failed on commit h1 of pull request peet/homelab#132, which I carried over from responder-bot/homelab", self.g.said(41))
        self.assertEqual(self.metric("dropped_total"), 1)
        self.run_once()
        self.assertEqual(self.g.changes[41]["status"], {"id": 14})
        self.assertIn("the checks failed on pull request peet/homelab#132, so nothing was merged", self.g.heard())
        self.assertIn("Change 41 is cancelled", self.g.heard())

    def test_a_diff_no_approval_carries_over(self):
        cases = {"changes the workflows under .forgejo": diff().replace("a/x.yml b/x.yml", "a/.forgejo/workflows/checks.yml b/.forgejo/workflows/checks.yml"),
                 "changes the workflows under .forgejo ": diff().replace("b/x.yml", "b/.forgejo/x.yml") + "rename from x.yml\nrename to .forgejo/x.yml\n",
                 "too big to read or has binary files": diff() + "Binary files a/a.png and b/a.png differ\n"}
        for reason, text in cases.items():
            with self.subTest(reason=reason):
                self.g.changes.clear(), self.f.pulls.clear(), self.m.state["changes"].clear(), self.m.state["pulls"].clear()
                self.fork_pull()
                self.f.diffs[131] = text
                self.run_once()
                number = max(self.g.changes)
                self.run_once()
                self.assertIn(reason.strip(), self.g.said(number))
                self.assertEqual(self.g.to("POST", f"/Assistance/Change/{number}/Timeline/Validation"), [])
                self.g.ask(number)                # asked by hand and approved all the same
                self.g.answer_all(number)
                self.run_once()
                self.assertEqual(self.branches(), [])

    def test_an_approval_given_before_it_said_what_it_covers_does_not_count(self):
        self.fork_pull()
        self.run_once()                           # the change is opened; what an approval covers is not said yet
        self.g.ask(41)
        self.g.answer_all(41)
        self.run_once()
        self.assertIn("An approval given before I had said here what it covers does not count, and I am asking again", self.g.said(41))
        self.run_once()
        self.assertEqual((self.branches(), len(self.asked())), ([], 1))
        self.g.answer_all(41)
        self.run_once()
        self.assertEqual(len(self.branches()), 1)

    def test_a_fork_it_does_not_know_is_left_for_a_person(self):
        self.recorded_and_asked(fork="mallory/homelab")
        self.assertIn("It comes from mallory/homelab, a fork, where no checks have run: a person pushes it", self.g.changes[41]["content"])
        self.assertIn("comes from a fork, where the checks never ran", self.g.said(41))
        self.g.ask(41)
        self.g.answer_all(41)
        self.run_once()
        self.assertEqual((self.asked(), self.branches()), ([], []))

    def test_a_change_written_by_hand_carries_nothing_over(self):
        self.g.add(content=self.listed)
        self.fork_pull(body="Change: https://itsm.example/front/change.form.php?id=4")
        self.g.ask()
        self.g.answer_all()
        self.run_once()
        self.assertIn("comes from a fork, where the checks never ran", self.g.said())
        self.assertEqual(self.branches(), [])

    def test_a_fork_cannot_call_its_change_standard(self):
        self.m.cfg["glpi"]["pull_category"] = 27
        self.recorded_and_asked(body="Trust me.\n\nChange type: standard\n")
        self.assertNotIn("category", self.g.changes[41])
        self.assertEqual(len(self.asked()), 1)
        self.assertNotIn("standard change", self.g.said(41))
        self.g.answer_all(41)
        self.run_once()
        self.assertNotIn("Change type", self.f.pulls[132]["body"])
        self.assertIn(self.link, self.f.pulls[132]["body"])

    def test_forgejo_refusing_the_branch_is_said_and_tried_again(self):
        self.recorded_and_asked()
        self.g.answer_all(41)
        self.f.branch_reply = (403, {"message": "branch is protected"})
        self.run_once()
        self.assertIn("Forgejo would not let me carry pull request peet/homelab#131 over", self.g.said(41))
        self.assertIn("--action=promote:pull-request failed", self.recorded())
        self.assertEqual((self.f.pulls[131]["state"], list(self.f.pulls)), ("open", [131]))
        self.f.branch_reply = None
        self.run_once()                           # too soon
        self.assertEqual(self.f.branches, {})
        self.run_once(300)
        self.assertEqual((self.f.pulls[132]["head"]["sha"], self.f.pulls[131]["state"]), ("h1", "closed"))

    def test_a_run_that_stopped_halfway_is_taken_up_and_cancels_nothing(self):
        self.recorded_and_asked()
        self.g.answer_all(41)
        self.g.edit_reply = (400, {"message": "no"})
        self.run_once()                           # carried over, but GLPI will not take the change's new line
        self.assertEqual((self.f.pulls[131]["state"], self.f.pulls[132]["state"]), ("open", "open"))
        self.f.checks["h1"] = "success"
        self.run_once()
        self.assertEqual((self.merges(), self.g.changes[41]["status"]), ([], {"id": 1}))
        self.m = self.merger()                    # a restart
        self.g.edit_reply = None
        self.run_once()
        self.assertIn(f"pulls/132</p>", self.g.changes[41]["content"])
        self.assertEqual(self.f.pulls[131]["state"], "closed")
        self.run_once()
        self.assertEqual((len(self.merges()), len(self.branches()), list(self.f.pulls)), (1, 1, [131, 132]))
        self.assertEqual(self.recorded().count("start --action=promote:pull-request"), 1)

    def test_a_comment_forgejo_refuses_does_not_leave_the_forks_open(self):
        self.recorded_and_asked()
        self.g.answer_all(41)
        self.f.comment_reply = (403, {"message": "token does not have at least one of required scope(s): [write:issue]"})
        self.run_once()
        self.assertEqual((self.f.pulls[131]["state"], self.f.pulls[132]["state"]), ("closed", "open"))
        self.assertNotIn("could not close", self.g.said(41))

    def test_nothing_is_pushed_unless_the_action_log_can_be_written(self):
        self.recorded_and_asked()
        self.g.answer_all(41)
        self.action_log_works(False)
        self.run_once()
        self.assertEqual((self.branches(), list(self.f.pulls)), ([], [131]))



class Sandboxed(Wired):
    """A commit from the agent's fork is checked in the sandbox on talos before the owner is asked."""

    forks, sandbox = (FORK,), "live"
    run_url = f"https://git.example/{REPO}/actions/runs/7"
    fork_pull, recorded_and_asked = Carrying.fork_pull, Carrying.recorded_and_asked
    asked, branches, merges = Carrying.asked, Carrying.branches, Carrying.merges

    def dispatches(self):
        return [c[2] for c in self.f.to("POST", f"/api/v1/repos/{REPO}/actions/workflows/sandbox.yml/dispatches")]

    def result(self, state, said, sha="h1"):
        self.f.sandbox[sha] = {"status": state, "description": said, "target_url": self.run_url}

    def test_the_owner_is_asked_once_the_checks_have_passed(self):
        self.recorded_and_asked()
        self.assertEqual(self.dispatches(), [{"ref": "main", "inputs": {"pull": "131", "sha": "h1"}}])
        self.assertEqual(self.asked(), [])                         # nothing has come of it yet
        self.assertIn("Its checks run in a sandbox first, with no network and no credentials, and I ask once they have passed", self.g.said(41))
        self.assertNotIn("Read the diff before approving, because nothing else has", self.g.said(41))
        self.run_once()
        self.assertEqual((self.asked(), len(self.dispatches())), ([], 1))
        self.result("success", "every check passed, with no network and no credentials")
        self.run_once()
        (ask,) = self.asked()
        self.assertIn("its checks have passed in a sandbox with no network and no credentials", ask[2]["submission_comment"])
        self.assertIn("What is left for you is whether it is the right change.", ask[2]["submission_comment"])
        self.assertIn(f"The checks passed on commit h1 in a sandbox on talos, with no network and no credentials: {self.run_url}", self.g.said(41))
        self.assertEqual((self.metric("sandbox"), self.metric("sandbox_passed_total")), (2, 1))
        self.run_once()
        self.assertEqual((len(self.asked()), len(self.dispatches())), (1, 1))

    def test_failed_checks_end_it_before_anyone_is_asked(self):
        self.recorded_and_asked()
        self.result("failure", "failed: Ansible lint; the service desk's tests pass")
        self.run_once()
        self.run_once()
        change = self.g.changes[41]
        self.assertEqual((self.asked(), self.f.pulls[131]["state"], change["status"]), ([], "closed", {"id": 13}))
        self.assertIn("Checks failed before approval: failed: Ansible lint; the service desk's tests pass", change["content"])
        self.assertIn("Pull request: https://git.example/peet/homelab/pulls/131", change["content"])     # what it listed is still there
        self.assertIn("The checks failed on commit h1 in the sandbox on talos: failed: Ansible lint", self.g.said(41))
        self.assertIn("nobody was asked: I have closed it and ended this change", self.g.said(41))
        self.assertIn("The service desk passes the failed checks to the agent", self.g.said(41))
        self.assertIn("the checks failed on pull request peet/homelab#131 before you were asked", self.g.heard())
        self.assertEqual((self.metric("sandbox_failed_total"), self.metric("sandbox_dropped_total"), self.branches()), (1, 1, []))

    def test_a_sandbox_that_says_nothing_does_not_hold_the_asking_for_ever(self):
        self.recorded_and_asked()
        self.run_once(1500)
        self.assertEqual(self.asked(), [])
        self.run_once(400)
        (ask,) = self.asked()
        self.assertIn("nothing has checked it yet: read its diff first", ask[2]["submission_comment"])
        self.assertIn("The sandbox checks gave no result for commit h1 in 30 minutes, so nothing has checked it.", self.g.said(41))
        self.assertEqual(self.metric("sandbox_unanswered_total"), 1)

    def test_a_sandbox_that_could_not_run_is_no_verdict_on_the_commit(self):
        self.recorded_and_asked()
        self.result("error", "could not run: pull request 131 could not be fetched")
        self.run_once()
        (ask,) = self.asked()
        self.assertIn("nothing has checked it yet", ask[2]["submission_comment"])
        self.assertIn("The sandbox on talos could not check commit h1: could not run: pull request 131 could not be fetched", self.g.said(41))
        self.assertEqual(self.f.pulls[131]["state"], "open")

    def test_a_dispatch_forgejo_refuses_is_said_and_the_owner_is_asked_as_before(self):
        self.f.dispatch_reply = (404, {"message": "workflow not found"})
        self.recorded_and_asked()
        (ask,) = self.asked()
        self.assertIn("nothing has checked it yet", ask[2]["submission_comment"])
        self.assertIn("I could not start the sandbox checks for commit h1 of pull request peet/homelab#131 (HTTP 404)", self.g.said(41))

    def test_a_new_commit_is_checked_anew(self):
        self.recorded_and_asked()
        self.f.push(head="h2", text=diff(blob="7777777", at=9), checks="pending")
        self.run_once()
        self.assertEqual([d["inputs"]["sha"] for d in self.dispatches()], ["h1", "h2"])

    def test_the_sandbox_status_is_not_one_of_the_checks_that_merge_it(self):
        self.recorded_and_asked()
        self.result("success", "every check passed")
        self.run_once()
        self.g.answer_all(41)
        self.run_once()
        self.run_once()                           # carried over: the commit has the sandbox's status and no other yet
        self.assertEqual(self.merges(), [])
        self.f.checks["h1"] = "success"
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h1")

    def test_a_pull_request_a_person_opened_is_not_sent_to_the_sandbox(self):
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.assertEqual((self.dispatches(), len(self.asked())), ([], 1))


class SandboxedInShadow(Sandboxed):
    """In shadow the result is said on the change and nothing follows from it."""

    sandbox = "shadow"

    def test_the_owner_is_asked_once_the_checks_have_passed(self):
        self.recorded_and_asked()
        self.assertEqual((len(self.dispatches()), len(self.asked())), (1, 1))      # asked at once, as before
        self.assertIn("nothing has checked it yet", self.asked()[0][2]["submission_comment"])
        self.assertIn("Read the diff before approving, because nothing else has", self.g.said(41))
        self.result("success", "every check passed")
        self.run_once()
        self.assertIn("The checks passed on commit h1 in a sandbox on talos", self.g.said(41))
        self.assertEqual((self.metric("sandbox"), len(self.asked())), (1, 1))

    def test_failed_checks_end_it_before_anyone_is_asked(self):
        self.recorded_and_asked()
        self.result("failure", "failed: Ansible lint")
        self.run_once()
        self.assertIn("The checks failed on commit h1 in the sandbox on talos: failed: Ansible lint", self.g.said(41))
        self.assertIn("Shadow mode: this is said and nothing else follows from it.", self.g.said(41))
        self.assertEqual((self.f.pulls[131]["state"], self.g.changes[41]["status"], self.metric("sandbox_dropped_total")), ("open", {"id": 1}, 0))
        self.g.answer_all(41)                     # and an approval still carries it over and merges it on its real checks
        self.run_once()
        self.f.checks["h1"] = "success"
        self.run_once()
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h1")

    def test_a_sandbox_that_says_nothing_does_not_hold_the_asking_for_ever(self):
        self.recorded_and_asked()
        self.assertEqual(len(self.asked()), 1)

    def test_a_sandbox_that_could_not_run_is_no_verdict_on_the_commit(self):
        self.recorded_and_asked()
        self.result("error", "could not run: no bwrap")
        self.run_once()
        self.assertIn("The sandbox on talos could not check commit h1: could not run: no bwrap", self.g.said(41))

    def test_a_dispatch_forgejo_refuses_is_said_and_the_owner_is_asked_as_before(self):
        self.f.dispatch_reply = (404, {"message": "workflow not found"})
        self.recorded_and_asked()
        self.assertEqual(len(self.asked()), 1)
        self.assertIn("I could not start the sandbox checks", self.g.said(41))

    def test_the_sandbox_status_is_not_one_of_the_checks_that_merge_it(self):
        pass   # the failing case above covers it: a failed sandbox status did not stop the merge



class Catalogue(Wired):
    """What a pull request says of itself is checked against the catalogue of standard changes on main."""

    barred = [{"filename": "runbooks/rules.toml", "status": "changed", "additions": 1, "deletions": 0}]

    def asked(self):
        return self.g.to("POST", "/Assistance/Change/41/Timeline/Validation")

    def claimed(self, files=None):
        self.f.add(body="A small thing.\n\nChange type: standard\n")
        if files is not None:
            self.f.files[131] = files
        self.run_once()
        self.run_once()

    def test_a_claim_that_touches_nothing_barred_holds(self):
        self.claimed()
        self.assertEqual(self.asked(), [])
        self.assertIn("A standard change: the owner approved this kind beforehand", self.g.changes[41]["content"])
        self.assertEqual(self.metric("standard_barred_total"), 0)

    def test_a_claim_that_touches_what_never_is_one_does_not_hold(self):
        self.claimed(self.barred)
        self.assertEqual(len(self.asked()), 1)
        self.assertIn("A normal change: it waits for peet's approval here", self.g.changes[41]["content"])
        self.assertIn("says it is a standard change, but it changes runbooks/rules.toml, which no standard change does "
                      "(servicedesk/standard-changes.toml on main). So it is a normal change, and I am asking peet.", self.g.said(41))
        self.assertEqual(self.metric("standard_barred_total"), 1)
        self.run_once()
        self.assertEqual((len(self.asked()), self.metric("standard_barred_total")), (1, 1))     # said and counted once

    def test_a_file_moved_out_of_a_barred_place_is_barred_by_where_it_was(self):
        self.claimed([{"filename": "notes/unbound.conf", "previous_filename": "dns/ruby/unbound.conf", "status": "renamed", "additions": 0, "deletions": 0}])
        self.assertEqual(len(self.asked()), 1)
        self.assertIn("it changes dns/ruby/unbound.conf", self.g.said(41))

    def test_with_no_catalogue_to_read_nothing_is_a_standard_change(self):
        self.f.catalogue = None
        self.claimed()
        self.assertEqual(len(self.asked()), 1)
        self.assertIn("servicedesk/standard-changes.toml on main could not be read, which no standard change does", self.g.said(41))

    def test_a_catalogue_that_is_not_toml_is_no_catalogue(self):
        self.f.catalogue = "never = [unclosed"
        self.claimed()
        self.assertEqual(len(self.asked()), 1)

    def test_files_that_cannot_be_read_bar_it(self):
        self.f.files_reply = (500, {"message": "no"})
        self.f.add(body="Change type: standard")
        self.assertFalse(self.run_once())                      # Forgejo is away: nothing is decided on a guess
        self.f.files_reply = (404, {"message": "gone"})
        self.run_once()
        self.run_once()
        self.assertIn("its files could not be read (HTTP 404)", self.g.said(41))

    def test_a_pull_request_whose_files_come_back_empty_is_not_taken_on_trust(self):
        self.claimed([])
        self.assertEqual(len(self.asked()), 1)
        self.assertIn("its files could not be listed", self.g.said(41))

    def test_the_catalogue_is_main_s_and_a_change_to_it_holds_from_the_next_look(self):
        self.claimed(self.barred)
        self.assertEqual(len(self.asked()), 1)
        self.f.catalogue = 'never = ["outside/**"]\n'
        self.f.add(132, body="Change type: standard")
        self.f.files[132] = self.barred
        self.run_once()
        self.run_once()
        self.assertIn("A standard change: the owner approved this kind beforehand", self.g.changes[42]["content"])

    def test_a_barred_one_its_author_merged_anyway_is_left_in_review_and_says_so(self):
        self.claimed(self.barred)
        self.f.pulls[131].update(merged=True, state="closed", merged_by={"login": "homelab-bot"})
        self.run_once()
        self.assertIn("was merged in Forgejo by homelab-bot, not on an approval here, although it changes runbooks/rules.toml, which no standard change does",
                      self.g.said(41))
        self.assertEqual(self.g.changes[41]["status"], {"id": 8})

    def test_patterns(self):
        for pattern, path, hit in (("**/ruby/**", "forgejo/ruby/nginx.conf", True), ("**/ruby/**", "ruby/x", True), ("**/ruby/**", "rubyish/x", False),
                                   ("apt/**", "apt/CLAUDE.md", True), ("apt/**", "apt", False), ("a/*.json", "a/b.json", True),
                                   ("a/*.json", "a/b/c.json", False), ("a/?.json", "a/b.json", True), ("a/?.json", "a/bc.json", False),
                                   (".forgejo/**", ".forgejo/workflows/checks.yml", True), ("a.b", "aXb", False)):
            self.assertEqual(cm.covered([pattern], path), hit, (pattern, path))

    def test_a_kind_that_is_not_well_formed_is_left_out_and_one_that_is_not_data_is_not_the_agents(self):
        got = cm.read_catalogue('never = ["x/**", 7, ""]\n[[kind]]\nname = "ok"\npaths = ["d/*.json"]\nmax_files = 1\nmax_lines = 5\nagent = true\n'
                                '[[kind]]\nname = "code"\npaths = ["d/*.py"]\nmax_files = 1\nmax_lines = 5\nagent = true\n'
                                '[[kind]]\nname = "Bad Name"\npaths = ["d/*.json"]\nmax_files = 1\nmax_lines = 5\n'
                                '[[kind]]\nname = "nolimit"\npaths = ["d/*.json"]\nmax_files = true\nmax_lines = 0\n'
                                '[[kind]]\nname = "saysyes"\npaths = ["d/*.json"]\nmax_files = 1\nmax_lines = 5\nagent = "yes"\n')
        self.assertEqual(got["never"], ["x/**"])
        self.assertEqual([(k["name"], k["agent"]) for k in got["kinds"]], [("ok", True), ("code", False), ("saysyes", False)])
        with self.assertRaises(ValueError):
            cm.read_catalogue("never = [")

    def test_the_catalogue_in_the_repository_is_what_it_says(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "standard-changes.toml")) as f:
            got = cm.read_catalogue(f.read())
        self.assertTrue(cm.covered(got["never"], "servicedesk/standard-changes.toml"))       # changing the rules is never standard
        for path in (".forgejo/workflows/checks.yml", "infra/scripts/apply.sh", "forgejo/ruby/git.conf", "outside/x", "router/CLAUDE.md",
                     "runbooks/root/etc/runbook-engine/rules.toml", "servicedesk/root/usr/local/bin/change-merge", "apt/x", ".claude/settings.json"):
            self.assertTrue(cm.covered(got["never"], path), path)
        for path in ("grafana/root/var/lib/grafana/dashboards/fleet.json", "glpi/services.json", "infra/README.md", "servicedesk/CLAUDE.md"):
            self.assertFalse(cm.covered(got["never"], path), path)
        mine = [k for k in got["kinds"] if k["agent"]]
        self.assertEqual([k["name"] for k in mine], ["dashboard"])
        for kind in got["kinds"]:
            self.assertFalse(any(cm.covered(got["never"], x) for x in kind["paths"]), kind["name"])


class Kinds(Wired):
    """A change of the agent's that is of a kind in the catalogue goes ahead with nobody asked."""

    forks, sandbox = (FORK,), "live"
    fork_pull, asked, branches, merges = Carrying.fork_pull, Carrying.asked, Carrying.branches, Carrying.merges
    dashboard = [{"filename": "grafana/dashboards/fleet.json", "status": "changed", "additions": 1, "deletions": 1}]

    def written(self, files=None, owners=True, **pull):
        """The agent's pull request, checked in the sandbox and passed."""
        self.fork_pull(**pull)
        if owners:
            self.g.tickets[17]["team"] = [{"type": "User", "id": OWNER, "role": "requester"}]
        self.f.files[131] = self.dashboard if files is None else files
        self.run_once()
        self.run_once()
        self.f.sandbox["h1"] = {"status": "success", "description": "every check passed", "target_url": f"https://git.example/{REPO}/actions/runs/7"}
        self.run_once()

    def test_a_dashboard_change_for_the_owners_own_ticket_is_carried_over_and_merged_unasked(self):
        self.written()
        self.assertEqual(self.asked(), [])
        (made,) = self.branches()
        self.assertEqual(made[2]["old_ref_name"], "h1")
        said = self.g.said(41)
        self.assertIn("A standard change of the kind “dashboard”, which peet approved beforehand (servicedesk/standard-changes.toml on main): it changes "
                      "1 file(s) and 2 line(s), all of that kind, its checks passed in the sandbox, and its ticket is peet's own. So nobody is asked", said)
        self.assertIn("As a standard change of the kind “dashboard” I have pushed commit h1", said)
        self.assertIn("needs no approval: it is a standard change of the kind “dashboard”, which you approved beforehand", self.g.heard())
        self.assertIn("start --action=promote:pull-request --targets=peet/homelab#131 trigger=GLPI change 41, a standard change of the kind dashboard commit=h1", self.recorded())
        new = self.f.pulls[132]
        self.assertIn("Carried over from pull request #131 of responder-bot/homelab, as a standard change of the kind “dashboard”, under change 41.", new["body"])
        change = self.g.changes[41]
        self.assertIn("A standard change of the kind “dashboard”: the owner approved this kind beforehand, so no approval is asked.", change["content"])
        self.assertNotIn("waits for peet's approval", change["content"])
        self.run_once()
        self.assertEqual(self.merges(), [])                    # its checks on talos have not passed yet
        self.f.checks["h1"] = "success"
        self.run_once()
        self.assertEqual(self.merges()[0][2]["head_commit_id"], "h1")
        self.assertIn("trigger=GLPI change 41, a standard change of the kind dashboard", self.recorded().split("merge:pull-request")[1])
        self.assertIn("Merged pull request peet/homelab#132 at commit h1, as a standard change of the kind “dashboard”.", self.g.said(41))
        self.assertEqual((change["status"], self.asked(), self.metric("pre_authorised_total")), ({"id": 6}, [], 1))

    def not_a_kind(self, why, **how):
        self.written(**how)
        (ask,) = self.asked()
        self.assertIn(f"Not a standard change: {why}. So peet is asked.", self.g.said(41))
        self.assertIn("its checks have passed in a sandbox", ask[2]["submission_comment"])
        self.assertEqual((self.branches(), self.metric("pre_authorised_total")), ([], 0))

    def test_a_ticket_someone_else_raised_is_asked_about(self):
        self.not_a_kind("ticket 17 was not raised by peet", owners=False)

    def test_more_lines_than_the_kind_allows_is_asked_about(self):
        self.not_a_kind("it is of no kind the catalogue lets the agent carry",
                        files=[{"filename": "grafana/dashboards/fleet.json", "status": "changed", "additions": 9, "deletions": 2}])

    def test_a_file_outside_the_kind_is_asked_about(self):
        self.not_a_kind("it is of no kind the catalogue lets the agent carry",
                        files=self.dashboard + [{"filename": "grafana/alerts.json", "status": "changed", "additions": 1, "deletions": 0}])

    def test_a_new_file_is_asked_about(self):
        self.not_a_kind("it adds, removes or renames a file",
                        files=[{"filename": "grafana/dashboards/new.json", "status": "added", "additions": 5, "deletions": 0}])

    def test_what_is_never_standard_is_asked_about_even_in_a_data_file(self):
        self.not_a_kind("it changes what is never a standard change",
                        files=[{"filename": "runbooks/list.json", "status": "changed", "additions": 1, "deletions": 0}])

    def test_a_pull_request_that_names_no_ticket_is_asked_about(self):
        self.not_a_kind("it does not name one ticket", body="The agent's change.\n")

    def test_a_kind_for_files_the_checks_run_is_not_the_agents(self):
        self.f.catalogue = 'never = []\n[[kind]]\nname = "rules"\npaths = ["grafana/dashboards/*.json", "grafana/*.yml"]\nmax_files = 2\nmax_lines = 20\nagent = true\n'
        self.not_a_kind("it is of no kind the catalogue lets the agent carry")

    def test_a_diff_that_changes_afterwards_spends_it_and_the_owner_is_asked(self):
        self.written()
        self.assertEqual(len(self.branches()), 1)
        self.f.push(132, head="h9", text=diff(added="+something else altogether"), checks="success")
        self.run_once()
        self.run_once()
        self.assertEqual((self.merges(), len(self.asked())), ([], 1))
        self.assertNotIn("standard", self.m.state["changes"]["41"])
        self.assertIn("The diff has changed since it was approved, so that approval no longer counts, and I am asking again.", self.g.said(41))

    def test_a_rebase_of_the_same_diff_keeps_it(self):
        self.written()
        self.f.push(132, head="h9", text=diff(blob="7777777", at=9), checks="success")
        self.run_once()
        self.assertEqual((self.merges()[0][2]["head_commit_id"], self.asked()), ("h9", []))

    def test_nothing_is_a_kind_without_the_sandbox(self):
        self.fork_pull()
        self.g.tickets[17]["team"] = [{"type": "User", "id": OWNER, "role": "requester"}]
        self.f.files[131] = self.dashboard
        self.run_once()
        self.run_once()
        self.f.sandbox["h1"] = {"status": "error", "description": "could not run: no bwrap", "target_url": ""}
        self.run_once()
        self.assertEqual((len(self.asked()), self.branches()), (1, []))       # no verdict from the sandbox: the owner is asked


class CarryingInShadow(Carrying):
    promote = "shadow"

    def test_its_change_asks_the_owner_in_its_own_words_and_nothing_is_pushed(self):
        self.recorded_and_asked()
        self.assertIn("a fork, where no checks have run: a person pushes it to peet/homelab", self.g.changes[41]["content"])
        self.assertIn("Shadow mode: I would ask peet now", self.g.said(41))
        self.assertEqual((self.asked(), self.metric("promotes")), ([], 0))
        self.g.ask(41)                            # asked by hand, and approved
        self.g.answer_all(41)
        self.run_once()
        self.assertIn("Shadow mode: approved. I would push commit h1 of pull request peet/homelab#131 to peet/homelab as branch agent/131-fix-backup-severity", self.g.said(41))
        self.assertEqual((self.branches(), self.recorded(), self.f.pulls[131]["state"]), ([], "", "open"))

    def test_a_refusal_closes_the_forks_pull_request_and_ends_the_change_with_the_owners_words(self):
        self.recorded_and_asked()
        self.g.ask(41, status=4)                  # asked by hand, and refused: a person closes it, as a person pushes it
        self.run_once()
        self.assertEqual((self.f.pulls[131]["state"], self.g.changes[41]["status"]), ("open", {"id": 1}))


for _name in [n for n in vars(Carrying) if n.startswith("test_") and n not in vars(CarryingInShadow)]:
    setattr(CarryingInShadow, _name, None)   # the rest is what it does when live


class Tickets(Wired):
    """A pull request names the tickets it settles, and each is told what becomes of the change."""

    classic = True
    names = "Change: https://itsm.example/front/change.form.php?id=4\n\nTicket: 17\n"

    def test_a_named_ticket_is_tied_to_the_change_and_both_are_told_once(self):
        self.g.ticket()
        self.g.add(content=self.listed)
        self.f.add(body=self.names)
        for _ in range(3):
            self.run_once()
        self.assertEqual(self.g.links, [(4, 17)])
        self.assertEqual(len(self.g.tickets[17]["followups"]), 1)
        self.assertIn("Change 4 covers this ticket: https://itsm.example/front/change.form.php?id=4", self.g.heard())
        self.assertIn("names ticket 17, so this change covers it: https://itsm.example/front/ticket.form.php?id=17", self.g.said())
        self.assertEqual(self.g.sessions, 0)

    def test_the_ticket_hears_of_the_merge(self):
        self.g.ticket()
        self.approved_change(body=self.names)
        self.run_once()
        self.assertEqual(len(self.merges()), 1)
        self.assertIn("Change 4: pull request peet/homelab#131 is merged.", self.g.heard())

    def test_a_ticket_given_by_its_address_or_with_a_hash_counts_and_one_in_a_sentence_does_not(self):
        for number in (17, 18, 19):
            self.g.ticket(number)
        self.g.add(content=self.listed)
        self.f.add(body=self.names.replace("Ticket: 17", "See Ticket: 19 for more.\nTicket: #18\nTicket: https://itsm.example/front/ticket.form.php?id=17"))
        self.run_once()
        self.assertEqual(sorted(self.g.links), [(4, 17), (4, 18)])
        self.assertEqual(self.g.heard(19), "")

    def test_a_ticket_that_is_closed_or_not_there_is_said_once_and_not_tied(self):
        self.g.ticket(17, status=6)
        self.g.add(content=self.listed)
        self.f.add(body=self.names + "Ticket: 99\n")
        for _ in range(3):
            self.run_once()
        self.assertEqual((self.g.links, self.g.heard()), ([], ""))
        self.assertEqual(self.g.said().count("which is closed or not there"), 2)

    def test_no_more_than_five_tickets(self):
        for number in range(1, 9):
            self.g.ticket(number)
        self.g.add(content=self.listed)
        self.f.add(body=self.names.replace("Ticket: 17", "\n".join(f"Ticket: {n}" for n in range(1, 9))))
        self.run_once()
        self.assertEqual(len(self.g.links), 5)

    def test_a_tie_glpi_refuses_still_leaves_each_naming_the_other(self):
        self.g.ticket()
        self.g.refuse_link = True
        self.g.add(content=self.listed)
        self.f.add(body=self.names)
        self.run_once()
        self.run_once()
        self.assertEqual(self.g.links, [])
        self.assertEqual(len(self.g.tickets[17]["followups"]), 1)
        self.assertEqual(len(self.g.to("POST", "/v1/Change_Ticket")), 1)

    def test_a_cancelled_change_tells_its_ticket(self):
        self.g.ticket()
        self.g.add(content=self.listed)
        self.f.add(body=self.names)
        self.run_once()
        self.f.pulls[131]["state"] = "closed"
        self.run_once()
        self.assertEqual(self.g.changes[4]["status"], {"id": 14})
        self.assertIn("Change 4 is cancelled", self.g.heard())

    def test_a_pull_request_merged_at_once_still_ties_its_ticket(self):
        self.g.ticket()
        self.g.add(content=self.listed)
        self.f.add(body=self.names + "Change type: standard\n", merged=True, state="closed", merged_by={"login": "homelab-bot"})
        self.run_once()
        self.assertEqual(self.g.links, [(4, 17)])
        self.assertIn("is merged", self.g.heard())


SHA = "abc1234def"      # the approved commit, which the merge puts on main as it is
LATER = "fed9876abc"    # main further on


class Landing(Wired):
    """A merged change is followed in the action log until the merge is shown applied."""

    follows = True
    classic = True
    names = "Change: https://itsm.example/front/change.form.php?id=4\n\nTicket: 17\n"

    def merged(self, **pull):
        self.g.ticket()
        self.approved_change(**dict({"head": SHA, "body": self.names}, **pull))
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def runner(self, detail="person: none", outcome="succeeded", host="talos", action="apply:merge", sha=SHA):
        self.loki.say(host, action=action, phase="finished", outcome=outcome, commit=sha, detail=detail, url="https://git.example/runs/9")

    def person(self, playbook="ci", host="lexie", commit=LATER, shipped_by=None, detail=""):
        self.loki.say(shipped_by or host, action=f"person-run:{playbook}", phase="finished", outcome="succeeded", commit=commit,
                      targets=host, detail=detail)

    def status(self, number=4):
        return self.g.changes[number]["status"]["id"]

    def test_a_merged_change_waits_in_testing_and_is_closed_when_the_runner_has_applied_it(self):
        self.merged()
        self.assertEqual(self.status(), 11)
        self.assertIn("I close this change once the action log shows the merge applied", self.g.said())
        self.run_once()
        self.assertEqual((self.status(), self.metric("applying")), (11, 1))
        self.loki.say("talos", action="apply:merge", phase="started", commit=SHA, targets="monitoring")
        self.runner(action="playbook:monitoring", detail="")
        self.run_once()
        self.assertEqual(self.status(), 11)       # one playbook is not the whole apply
        self.runner()
        self.run_once()
        self.assertEqual(self.status(), 6)
        self.assertIn("The runner applied the merge of pull request peet/homelab#131, commit abc1234def: https://git.example/runs/9. I have closed this change.", self.g.said())
        self.assertIn("Change 4 is applied and closed: https://itsm.example/front/change.form.php?id=4", self.g.heard())
        self.assertEqual((self.metric("closed_total"), self.metric("applying"), self.metric("unapplied")), (1, 0, 0))
        said = len(self.g.changes[4]["followups"])
        self.run_once()
        self.assertEqual(len(self.g.changes[4]["followups"]), said)

    def test_an_entry_another_host_shipped_is_not_the_runners(self):
        self.merged()
        self.runner(host="moby")
        self.run_once()
        self.assertEqual(self.status(), 11)

    def test_an_entry_for_another_commit_says_nothing_of_this_one(self):
        self.merged()
        self.runner(sha=LATER, detail=f"after {SHA}")
        self.run_once()
        self.assertEqual(self.status(), 11)

    def test_the_merge_commit_is_asked_of_forgejo(self):
        self.f.merged_as = LATER                  # a rebase onto main gave it another commit
        self.merged()
        self.f.checks[LATER] = "success"
        self.runner()
        self.run_once()
        self.assertEqual(self.status(), 11)
        self.runner(sha=LATER)
        self.run_once()
        self.assertEqual(self.status(), 6)

    def test_a_failed_playbook_leaves_it_in_review_and_is_counted_until_a_person_ends_it(self):
        self.merged()
        self.runner(action="playbook:apps", outcome="failed", detail="")
        self.runner(outcome="failed")
        self.run_once()
        self.assertEqual(self.status(), 8)
        self.assertIn("is merged, but I cannot show it applied: playbook:apps failed on the runner: https://git.example/runs/9", self.g.said())
        self.assertIn("Change 4 is merged, but not shown applied", self.g.heard())
        self.assertEqual((self.metric("unapplied"), self.metric("unapplied_total")), (1, 1))
        said = len(self.g.changes[4]["followups"])
        self.run_once()
        self.m = self.merger()                    # and after a restart
        self.run_once()
        self.assertEqual((len(self.g.changes[4]["followups"]), self.metric("unapplied")), (said, 1))
        self.g.changes[4]["status"] = {"id": 6}   # the owner looked, and closed it
        self.run_once()
        self.assertEqual((self.metric("unapplied"), self.metric("unapplied_total")), (0, 1))

    def test_an_apply_never_seen_is_left_in_review_after_two_hours(self):
        self.merged()
        self.run_once(7000)
        self.assertEqual(self.status(), 11)
        self.run_once(300)
        self.assertEqual(self.status(), 8)
        self.assertIn("two hours on, the action log shows no apply of it by the runner", self.g.said())

    def test_a_run_that_failed_after_the_playbooks_is_not_applied(self):
        self.merged()
        self.runner()
        self.f.checks[SHA] = "pending"            # OpenTofu and the drift report are still to come
        self.run_once()
        self.assertEqual(self.status(), 11)
        self.f.checks[SHA] = "failure"
        self.run_once()
        self.assertEqual(self.status(), 8)
        self.assertIn("its run on main failed after the playbooks", self.g.said())

    def test_a_runner_that_does_not_apply_is_said(self):
        self.merged()
        self.runner(outcome="refused")
        self.run_once()
        self.assertEqual(self.status(), 8)
        self.assertIn("the runner did not apply it (refused)", self.g.said())

    def test_what_is_left_for_a_person_keeps_it_in_review_until_their_playbook_has_run(self):
        self.merged()
        self.runner(detail="person: ci:lexie,talos outside:ruby")
        self.run_once()
        self.assertEqual((self.status(), self.metric("waiting_for_person")), (8, 1))
        self.assertIn("Left for a person, from a checkout that has this commit: ci.yml for lexie, talos; outside.yml for ruby. "
                      "I close this change when the action log shows each of those runs.", self.g.said())
        self.assertIn("A person still has to apply the rest", self.g.heard())
        self.f.later = {LATER}
        self.person("ci", "lexie")
        self.person("outside", "ruby")
        self.run_once()
        self.assertEqual(self.status(), 8)        # talos is still to come
        self.m = self.merger()                    # and after a restart
        self.person("ci", "talos", commit=SHA)    # from a checkout at the merge itself
        self.run_once()
        self.assertEqual(self.status(), 6)
        self.assertIn("Every playbook this change waited for has run from a checkout that has the merge: ci:lexie, ci:talos, outside:ruby. I have closed this change.",
                      self.g.said())
        self.assertIn("Change 4 is applied and closed", self.g.heard())
        self.assertEqual((self.metric("waiting_for_person"), self.metric("closed_total")), (0, 1))

    def test_a_run_that_proves_nothing_does_not_close_it(self):
        self.merged()
        self.runner(detail="person: ci:lexie")
        self.run_once()
        self.f.later = {LATER}
        self.person(commit="0ddba11")                      # a checkout from before the merge
        self.person(commit="unknown")                      # a commit Forgejo does not have
        self.person(shipped_by="moby")                     # another host says lexie was done
        self.person(detail="uncommitted")                  # a checkout with changes of its own
        self.person("fleet")                               # another playbook
        self.run_once()
        self.assertEqual(self.status(), 8)
        self.person()
        self.run_once()
        self.assertEqual(self.status(), 6)

    def test_what_no_playbook_applies_is_left_to_the_owner_to_close(self):
        self.merged()
        self.runner(detail="person: hand:router")
        self.run_once()
        self.assertEqual(self.status(), 8)
        self.assertIn("Changed as well, and applied by no playbook: router. Close this change yourself once that is done.", self.g.said())
        self.assertEqual(self.m.state["landing"], {})
        self.assertEqual(self.metric("waiting_for_person"), 0)

    def test_playbooks_and_something_by_hand_ends_with_the_owner(self):
        self.merged()
        self.runner(detail="person: ci:lexie hand:router")
        self.run_once()
        self.person(commit=SHA)
        self.run_once()
        self.assertEqual(self.status(), 8)
        self.assertIn("Every playbook this change waited for has run. What no playbook applies is still yours: router.", self.g.said())
        self.assertEqual(self.m.state["landing"], {})

    def test_an_opentofu_plan_the_runner_refused_is_for_a_person(self):
        self.merged()
        self.runner(action="tofu:apply", outcome="refused", detail="plan deletes or replaces a resource")
        self.runner()
        self.run_once()
        self.assertEqual(self.status(), 8)
        self.assertIn("applied by no playbook: OpenTofu, whose plan deletes or replaces something", self.g.said())

    def test_an_action_log_that_cannot_be_read_closes_nothing_and_stops_no_merge(self):
        self.loki.down = True
        self.merged()
        self.runner()
        self.assertTrue(self.run_once())
        self.assertEqual(self.status(), 11)
        self.loki.down = False
        self.run_once()
        self.assertEqual(self.status(), 6)

    def test_a_change_a_person_ended_is_followed_no_further(self):
        self.merged()
        self.g.changes[4]["status"] = {"id": 6}
        said = len(self.g.changes[4]["followups"])
        self.runner(outcome="failed")
        self.run_once()
        self.assertEqual((len(self.g.changes[4]["followups"]), self.m.state["landing"]), (said, {}))

    def test_a_standard_change_merged_by_its_author_is_followed_too(self):
        self.g.ticket()
        self.g.add(content=self.listed)
        when = datetime.datetime.fromtimestamp(self.now + 30, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.f.add(head=SHA, body=self.names + "Change type: standard\n", merged=True, state="closed", merged_at=when,
                   merge_commit_sha=SHA, merged_by={"login": "homelab-bot"})
        self.run_once()
        self.assertEqual(self.status(), 11)
        self.assertIn("as a standard change, which needs no approval. I close this change once the action log shows the merge applied", self.g.said())
        self.runner()
        self.run_once()
        self.assertEqual(self.status(), 6)

    def test_text_in_the_log_cannot_pass_as_what_is_left(self):
        self.merged()
        self.runner(detail="person: ci:lexie hand:<b>x</b> ../x:y ci:Not_A_Host")
        self.run_once()
        self.assertIn("ci.yml for lexie.", self.g.said())
        self.assertNotIn("<b>", self.g.said())
        self.assertEqual(self.m.state["landing"]["4"]["needs"], ["ci:lexie"])


ADVICE = {"verdict": "sound", "advice": "Moves the GLPI agent to 1.22.\n- Nothing found.", "cost": 0.12, "confidence": 80, "file": "r.md", "refused": 0}


class Responder(Web):
    """The responder as far as change-merge uses it: POST /review answers with advice."""

    def __init__(self):
        super().__init__()
        self.reply = (200, dict(ADVICE))

    def answer(self, method, path, body, query):
        return self.reply if (method, path) == ("POST", "/review") else (404, None)


class Advice(Wired):
    """A pull request the agent did not write is read by it, and what it says goes on the change as
    advice: words for the owner, which ask, merge and refuse nothing."""

    follows = True
    forks = (FORK,)

    def setUp(self):
        self.r = Responder()
        self.addCleanup(self.r.stop)
        self.advice = {"mode": "on", "url": self.r.url, "token": "rt", "per_day": ""}
        self.held = None   # a list keeps the requests back, as a run that takes its time does
        super().setUp()

    def merger(self, mode="live"):
        m = super().merger(mode)
        m.spawn = lambda work: self.held.append(work) if self.held is not None else work()
        return m

    def open_pull(self, text=None, **pull):
        """A pull request of the owner's under a change that names it, looked at once."""
        self.g.add(content=self.listed)
        self.f.add(**dict({"head": SHA}, **pull))
        if text is not None:
            self.f.diffs[131] = text
        self.run_once()

    def says(self, **answer):
        self.r.reply = (200, dict(ADVICE, **answer))

    def approve(self):
        self.g.ask()
        self.g.answer_all()
        self.run_once()

    def applied(self, outcome="succeeded"):
        self.loki.say("talos", action="apply:merge", phase="finished", outcome=outcome, commit=SHA, detail="person: none", url="https://git.example/runs/9")
        self.run_once()

    def asked(self):
        return self.r.to("POST", "/review")

    def counted(self, name):
        with open(os.path.join(self.dir.name, "m.prom")) as f:
            return float(re.search(rf"^change_merge_{re.escape(name)} (\S+)$", f.read(), re.M).group(1))

    def scored(self):
        return tuple(self.counted(f'advice_scored_total{{result="{r}"}}') for r in ("match", "miss", "no-reference"))

    def order(self, number=41):
        """What a change got of these, in the order it got them: the agent's advice, word that none
        comes, and the request for the owner's approval."""
        got = []
        for method, path, body, *_ in self.g.calls:
            if (method, path) == ("POST", f"/Assistance/Change/{number}/Timeline/Validation"):
                got.append("asked")
            elif (method, path) == ("POST", f"/Assistance/Change/{number}/Timeline/Followup"):
                text = str((body or {}).get("content"))
                got += ["advice"] if "Advice from the agent" in text else ["none"] if "The agent gives no advice" in text else []
        return got

    def test_a_pull_request_the_agent_did_not_write_gets_its_advice_on_the_change(self):
        self.open_pull()
        (call,) = self.asked()
        self.assertEqual(call[3]["Authorization"], "Bearer rt")
        self.assertEqual((call[2]["pull"], call[2]["title"], call[2]["diff"]), ("peet/homelab#131", "glpi-agent: 1.22", diff()))
        said = self.g.said()
        self.assertIn("Advice from the agent – not an approval. It read commit abc1234def of the pull request and found nothing that should "
                      "hold the approval up, 80% sure:", said)
        self.assertIn("<p>Moves the GLPI agent to 1.22.</p><ul><li>Nothing found.</li></ul>", said)
        self.assertIn("The run cost $0.12. Nothing is asked, merged or refused on this advice: only peet's approval counts.", said)
        self.assertEqual((self.counted('advice_total{verdict="sound"}'), self.counted("advice_cost_usd_total"), self.counted("advice")), (1, 0.12, 1))
        for _ in range(3):
            self.run_once()
        self.assertEqual((len(self.asked()), self.merges()), (1, []))   # asked once, and advice merges nothing

    def test_concerns_do_not_stop_what_the_owner_approved(self):
        self.says(verdict="concerns", advice="- x.yml:10 – this stops the agent on every host.")
        self.open_pull()
        self.assertIn("and has concerns to look at before approving, 80% sure:", self.g.said())
        self.approve()
        self.assertEqual(len(self.merges()), 1)
        self.assertIn("trigger=GLPI change 4 approved by peet", self.recorded())   # the approval, and nothing the agent said

    def test_sound_advice_is_borne_out_by_a_merge_shown_applied(self):
        self.open_pull()
        self.approve()
        self.assertEqual(self.scored(), (0, 0, 0))            # merged is not yet applied
        self.applied()
        self.assertEqual((self.g.changes[4]["status"]["id"], self.scored()), (6, (1, 0, 0)))
        self.assertEqual((self.counted("advice_confidence_scored_sum"), self.counted("advice_confidence_scored_count")), (80, 1))
        self.run_once()
        self.assertEqual(self.scored(), (1, 0, 0))            # once

    def test_concerns_about_a_change_that_went_in_cleanly_are_a_miss(self):
        self.says(verdict="concerns")
        self.open_pull()
        self.approve()
        self.applied()
        self.assertEqual(self.scored(), (0, 1, 0))

    def unapplied(self, verdict):
        self.says(verdict=verdict)
        self.open_pull()
        self.approve()
        self.applied("failed")
        self.assertEqual(self.g.changes[4]["status"]["id"], 8)
        return self.scored()

    def test_a_merge_not_shown_applied_is_a_miss_for_sound(self):
        self.assertEqual(self.unapplied("sound"), (0, 1, 0))

    def test_a_merge_not_shown_applied_bears_out_concerns(self):
        self.assertEqual(self.unapplied("concerns"), (1, 0, 0))

    def dropped(self, verdict):
        self.says(verdict=verdict)
        self.open_pull()
        self.f.pulls[131]["state"] = "closed"
        self.run_once()
        self.assertEqual(self.g.changes[4]["status"]["id"], 14)
        return self.scored()

    def test_a_pull_request_closed_unmerged_is_a_miss_for_sound(self):
        self.assertEqual(self.dropped("sound"), (0, 1, 0))

    def test_a_pull_request_closed_unmerged_bears_out_concerns(self):
        self.assertEqual(self.dropped("concerns"), (1, 0, 0))

    def test_a_diff_changed_before_it_went_in_bears_out_concerns_and_says_nothing_of_sound(self):
        self.open_pull()
        self.f.push(131, head="h2", text=diff("+another line"))
        self.says(verdict="concerns")
        self.run_once()
        self.assertEqual(self.scored(), (0, 0, 1))            # sound, then changed: the records do not say why
        self.assertEqual(len(self.asked()), 2)                # and the new diff is read
        self.assertIn("It read commit h2 of the pull request and has concerns", self.g.said())
        self.f.push(131, head="h3", text=diff("+a third line"))
        self.run_once()
        self.assertEqual(self.scored(), (1, 0, 1))

    def test_a_refusal_and_then_another_diff_is_a_miss_for_sound(self):
        self.open_pull()
        self.g.ask()
        self.g.answer_all(status=4)
        self.run_once()
        self.assertEqual(self.scored(), (0, 0, 0))            # refused, and the pull request still stands as it was
        self.f.push(131, head="h2", text=diff("+another line"))
        self.run_once()
        self.assertEqual(self.scored(), (0, 1, 0))
        self.f.push(131, head="h3", text=diff("+a third line"))
        self.run_once()
        self.assertEqual(self.scored(), (0, 1, 1))            # the old refusal is not read again for the next diff

    def test_a_rebase_is_the_same_diff_and_is_not_read_again(self):
        self.open_pull()
        self.f.push(131, head="h1r", text=diff(blob="9999999", at=40))
        self.run_once()
        self.assertEqual((len(self.asked()), self.scored()), (1, (0, 0, 0)))

    def test_a_few_diffs_of_one_change_are_read_and_no_more(self):
        self.open_pull()
        for n in range(5):
            self.f.push(131, head=f"h{n}", text=diff(f"+line {n}"))
            self.run_once()
        self.assertEqual(len(self.asked()), cm.ADVICE_MAX)

    def test_the_agents_own_pull_request_gets_none_before_or_after_it_is_carried_over(self):
        self.g.ticket()
        p = self.f.add(body="The agent's change.\n\nTicket: 17\n", checks="pending", user={"login": "responder-bot"})
        p["head"] = {"ref": "fix/x", "sha": "h1", "repo": {"full_name": FORK}}
        self.run_once()
        self.run_once()
        self.g.answer_all(41)
        for _ in range(3):
            self.run_once()
        self.assertEqual(len(self.f.to("POST", f"/api/v1/repos/{REPO}/branches")), 1)   # carried over
        self.assertEqual(self.asked(), [])

    def test_a_standard_change_asks_nobody_and_gets_none(self):
        self.f.add(body="Bump a version.\n\nChange type: standard\n")
        for _ in range(3):
            self.run_once()
        self.assertEqual(self.asked(), [])

    def test_the_owner_is_asked_once_the_advice_is_on_the_change(self):
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.assertEqual((len(self.asked()), self.order()), (1, ["advice"]))   # read, and nobody asked yet
        self.assertIn("The agent reads the diff first, and I ask peet once its advice is on this change.", self.g.said(41))
        self.run_once()
        self.assertEqual(self.order(), ["advice", "asked"])   # the request for approval is the last thing on the change
        self.assertEqual(self.pauses, [])                     # a pass after the advice: no second to let turn
        for _ in range(3):
            self.run_once()
        self.assertEqual((len(self.asked()), self.order()), (1, ["advice", "asked"]))
        self.g.answer_all(41)
        self.run_once()
        self.assertEqual(len(self.merges()), 1)

    def test_the_owner_is_not_asked_while_the_agent_reads(self):
        self.held = []
        self.f.add(body="")
        for _ in range(4):
            self.run_once()
        self.assertEqual((len(self.held), self.order()), (1, []))
        self.held.pop()()
        self.run_once()
        self.assertEqual(self.order(), ["advice", "asked"])   # written and asked in the one pass
        self.assertEqual(self.pauses, [cm.ASK_AFTER])         # but in a later second, or GLPI shows the request first: change 57

    def test_a_run_that_failed_is_said_and_then_the_owner_is_asked(self):
        self.r.reply = (200, {"verdict": "failed", "error": "claude failed (error_max_budget_usd)", "cost": 0.5})
        self.f.add(body="")
        for _ in range(3):
            self.run_once()
        self.assertEqual(self.order(), ["none", "asked"])

    def test_a_diff_that_is_not_sent_holds_nothing_up(self):
        self.f.add(body="")
        self.f.diffs[131] = diff("+" + "x" * cm.ADVICE_DIFF)
        self.run_once()
        self.run_once()
        self.assertEqual((self.asked(), self.order()), ([], ["none", "asked"]))

    def test_a_busy_responder_holds_the_request_up_for_a_quarter_of_an_hour_and_no_longer(self):
        self.r.down = True
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.run_once(cm.ADVICE_AGAIN)
        self.run_once(2 * cm.ADVICE_AGAIN)
        self.assertEqual((len(self.asked()), self.order()), (3, []))
        self.run_once()
        self.assertEqual(self.order(), ["none", "asked"])
        self.assertIn("the responder was busy or away each time I asked", self.g.said(41))

    def test_with_no_answer_in_half_an_hour_the_owner_is_asked_without_it(self):
        self.held = []
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.run_once(cm.ADVICE_WAIT - 120)
        self.assertEqual(self.order(), [])
        self.run_once(180)
        self.assertEqual(self.order(), ["none", "asked"])
        self.held.pop()()
        self.run_once()
        self.assertEqual(self.order(), ["none", "asked"])     # what comes now is counted and not written under the request
        self.assertEqual(self.counted("advice_cost_usd_total"), 0.12)

    def test_a_diff_that_changes_while_the_agent_reads_is_read_again_before_the_owner_is_asked(self):
        self.held = []
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.f.push(131, head="h2", text=diff("+another line"))
        self.run_once()
        self.assertEqual((len(self.held), self.order()), (2, []))
        for work in self.held:
            work()
        self.run_once()
        self.assertEqual(self.order(), ["advice", "asked"])
        self.assertIn("It read commit h2 of the pull request", self.g.said(41))

    def test_a_diff_that_changes_after_the_owner_was_asked_gets_its_advice_under_the_request(self):
        self.f.add(body="")
        for _ in range(3):
            self.run_once()
        self.f.push(131, head="h2", text=diff("+another line"))
        self.run_once()
        self.assertEqual(self.order(), ["advice", "asked", "advice"])   # the request stands, and is not made twice

    def test_with_advice_switched_off_the_owner_is_asked_at_once(self):
        self.advice = None
        self.m = self.merger()
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.assertEqual((self.asked(), self.order()), ([], ["asked"]))

    def test_a_busy_responder_is_asked_again_a_few_times_and_then_it_is_said(self):
        self.r.down = True
        self.open_pull()
        self.run_once()
        self.assertEqual(len(self.asked()), 1)                # not again within five minutes
        self.run_once(cm.ADVICE_AGAIN)
        self.run_once(2 * cm.ADVICE_AGAIN)
        self.assertEqual(len(self.asked()), 3)
        self.assertNotIn("The agent gives no advice", self.g.said())
        self.run_once(3 * cm.ADVICE_AGAIN)
        self.assertIn("The agent gives no advice on commit abc1234def: the responder was busy or away each time I asked. Nothing else depends on it.", self.g.said())
        self.r.down = False
        self.run_once(3600)
        self.assertEqual((len(self.asked()), self.counted('advice_total{verdict="none"}')), (3, 1))
        self.assertEqual(self.m.state["advice_day"]["runs"], 0)   # nothing ran, so nothing of the day's limit is spent

    def test_a_run_that_failed_is_said_with_what_it_cost(self):
        self.r.reply = (200, {"verdict": "failed", "error": "claude failed (error_max_budget_usd)", "cost": 0.5})
        self.open_pull()
        self.assertIn("The agent gives no advice on commit abc1234def: its run did not finish (claude failed (error_max_budget_usd)).", self.g.said())
        self.assertEqual((self.counted("advice_cost_usd_total"), self.counted('advice_total{verdict="none"}')), (0.5, 1))
        self.run_once()
        self.assertEqual(len(self.asked()), 1)

    def test_a_request_the_responder_refuses_is_no_advice(self):
        self.r.reply = (400, None)
        self.open_pull()
        self.assertIn("its run did not finish", self.g.said())
        self.assertEqual(len(self.asked()), 1)

    def test_what_it_cost_this_month_starts_again_with_the_month(self):
        self.open_pull()
        self.assertEqual(self.counted("advice_cost_month_usd"), 0.12)
        self.run_once(40 * 86400)
        self.assertEqual((self.counted("advice_cost_month_usd"), self.counted("advice_cost_usd_total")), (0, 0.12))

    def test_advice_with_no_verdict_is_shown_and_never_compared(self):
        self.says(verdict="unsure")
        self.open_pull()
        self.assertIn("of the pull request and gave no verdict:", self.g.said())
        self.approve()
        self.applied()
        self.assertEqual((self.scored(), self.counted('advice_total{verdict="none"}')), ((0, 0, 0), 1))

    def test_it_may_say_it_cannot_judge(self):
        self.says(verdict="cannot", advice="This changes the router, which I cannot see.")
        self.open_pull()
        self.assertIn("and could not judge it:", self.g.said())
        self.assertNotIn("% sure", self.g.said())
        self.assertEqual(self.counted('advice_total{verdict="cannot"}'), 1)

    def test_a_word_that_is_none_of_its_verdicts_is_no_advice(self):
        self.says(verdict="approved")
        self.open_pull()
        self.assertNotIn("Advice from the agent", self.g.said())
        self.assertEqual(self.merges(), [])

    def test_a_diff_too_large_for_one_run_is_not_sent(self):
        self.open_pull(text=diff("+" + "x" * cm.ADVICE_DIFF))
        self.assertEqual(self.asked(), [])
        self.assertIn("The agent gives no advice on commit abc1234def: its diff is too large for one run, or has binary files.", self.g.said())

    def test_the_days_limit_is_said_and_holds(self):
        self.advice["per_day"] = "1"
        self.m = self.merger()
        self.open_pull()
        self.f.push(131, head="h2", text=diff("+another line"))
        self.run_once()
        self.assertEqual(len(self.asked()), 1)
        self.assertIn("The agent gives no advice on commit h2: it has been asked 1 times today, which is the day's limit.", self.g.said())

    def test_advice_that_comes_after_the_merge_says_so_and_is_not_compared(self):
        self.held = []
        self.open_pull()
        self.approve()
        self.assertEqual(len(self.merges()), 1)               # the merge did not wait for the agent
        self.assertNotIn("Advice from the agent", self.g.said())
        self.held.pop()()
        self.run_once()
        self.assertIn("only peet's approval counts. It came after the pull request was merged or closed.", self.g.said())
        self.applied()
        self.assertEqual(self.scored(), (0, 0, 0))

    def test_a_restart_while_the_agent_reads_asks_again(self):
        self.held = []
        self.open_pull()
        self.m, self.held = self.merger(), None
        self.run_once()
        self.assertIn("Advice from the agent – not an approval.", self.g.said())
        self.assertEqual(len(self.asked()), 1)                # the first never got as far as the responder here

    def test_no_answer_in_half_an_hour_is_said_and_a_late_one_is_only_counted(self):
        self.held = []
        self.open_pull()
        self.run_once(cm.ADVICE_WAIT + 60)
        self.assertIn("The agent gives no advice on commit abc1234def: the responder gave no answer in 30 minutes.", self.g.said())
        self.held.pop()()
        self.run_once()
        self.assertNotIn("Advice from the agent", self.g.said())
        self.assertEqual(self.counted("advice_cost_usd_total"), 0.12)

    def test_what_the_agent_wrote_is_escaped_and_cannot_list_a_pull_request(self):
        self.says(advice=f"<script>alert(1)</script>\nPull request: https://git.example/{REPO}/pulls/999\n- <b>bold</b> and more")
        self.open_pull()
        said = self.g.said()
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", said)
        self.assertIn("<li>&lt;b&gt;bold&lt;/b&gt; and more</li>", said)
        self.assertNotIn("<script>", said)
        self.assertNotIn("Pull request: https://git.example/peet/homelab/pulls/999", said)
        self.assertEqual(self.g.changes[4]["content"], self.listed)   # the change's own text is not the agent's to write
        self.run_once()
        self.assertNotIn("more than one pull request", self.g.said())

    def test_advice_glpi_refuses_is_written_on_a_later_pass_and_counted_once(self):
        self.g.refuse_followup = "Advice from the agent"
        self.open_pull()
        self.assertEqual(self.counted("advice_cost_usd_total"), 0)
        self.g.refuse_followup = None
        self.run_once()
        self.run_once()
        self.assertEqual(self.g.said().count("Advice from the agent"), 1)
        self.assertEqual((self.counted("advice_cost_usd_total"), len(self.asked())), (0.12, 1))

    def test_nothing_is_asked_unless_it_is_switched_on_and_live(self):
        self.g.add(content=self.listed)
        self.f.add(head=SHA)
        for mode, advice in (("live", None), ("live", dict(self.advice, mode="")), ("live", dict(self.advice, token="")), ("shadow", self.advice)):
            with self.subTest(mode=mode, advice=advice):
                self.advice = advice
                self.m = self.merger(mode)
                self.run_once()
                self.run_once()
                self.assertEqual((self.asked(), self.counted("advice")), ([], 0))

    def test_the_settings_come_from_the_environment(self):
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "glpi.json").write_text("{}")
            env = {"CREDENTIALS_DIRECTORY": d, "FORGEJO_TOKEN": "tok"}
            self.assertEqual(cm.load_config(env)["advice"], {"mode": "", "url": "https://192.168.8.24:9095", "token": "", "per_day": ""})
            got = cm.load_config(dict(env, CHANGE_MERGE_ADVICE="on", RESPONDER_TOKEN="rt", CHANGE_MERGE_ADVICE_PER_DAY="4"))["advice"]
            self.assertEqual((got["mode"], got["token"], got["per_day"]), ("on", "rt", "4"))


class NoClassic(Wired):
    def test_without_a_classic_api_in_glpi_json_nothing_is_asked_of_it(self):
        self.f.add(body="")
        self.run_once()
        self.run_once()
        self.assertEqual([c for c in self.g.calls if c[1].startswith("/v1/")], [])
        self.assertNotIn("rolloutplancontent", self.g.only())
        self.assertEqual(self.metric("plans_unwritten_total"), 0)


if __name__ == "__main__":
    unittest.main()
