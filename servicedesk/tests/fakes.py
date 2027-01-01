"""Local stand-ins for everything the service desk talks to, and a clock the tests move by hand."""
import base64
import importlib.machinery
import importlib.util
import json
import pathlib
import re
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "root/usr/local/bin/service-desk"
loader = importlib.machinery.SourceFileLoader("service_desk", str(SCRIPT))
spec = importlib.util.spec_from_loader("service_desk", loader)
sd = importlib.util.module_from_spec(spec)
loader.exec_module(sd)


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Server:
    """An HTTP server on a free port whose answers come from `self.answer(method, path, query, body)`."""

    def __init__(self):
        self.calls, self.down, self.headers = [], False, {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                size = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(size) if size else b""
                parsed = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(parsed.query))
                if self.headers.get("Content-Type", "").startswith("application/json") and raw:
                    body = json.loads(raw)
                elif raw:
                    body = dict(urllib.parse.parse_qsl(raw.decode()))
                else:
                    body = None
                outer.headers = dict(self.headers)
                outer.calls.append((self.command, parsed.path, query, body, dict(self.headers)))
                if outer.down:
                    status, reply = 503, {"error": "down"}
                else:
                    status, reply = outer.answer(self.command, parsed.path, query, body, parsed.query)
                data = json.dumps(reply).encode() if reply is not None else b""
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = handle_any

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def answer(self, method, path, query, body, raw_query):
        return 404, None

    def to(self, path):
        return [c for c in self.calls if c[1] == path]


class FakeGlpi(Server):
    def __init__(self):
        super().__init__()
        self.tickets, self.next_id = {}, 1
        self.refuse_create, self.login_status, self.fail_get = False, 200, set()
        self.token_n = 1       # `expire_tokens()` makes every earlier token invalid, as an expired one is
        # GLPI's numbers are its own: never the same as the desk's row ids, so a mix-up shows
        self.changes, self.refuse_change, self.next_change = {}, False, 500
        self.sessions, self.classic_reply = 0, None   # classic sessions open now; a (status, body) to refuse an update with
        self.links, self.refuse_link = [], False       # (change, ticket) pairs tied through the classic API
        self.stuck = set()                             # (type, id) of members GLPI will not remove
        self.refuse_ask = False                        # whether an approval can be asked for
        self.refuse_tied = False                       # whether a ticket's changes can be read
        self.problems, self.refuse_problem, self.next_problem = {}, False, 900
        self.problem_links, self.refuse_problem_link = [], False   # (problem, ticket) pairs tied through the classic API

    def add(self, name, content="", external_id=None, team=()):
        """A ticket somebody else opened."""
        number, self.next_id = self.next_id, self.next_id + 1
        self.tickets[number] = {"id": number, "name": name, "content": content, "external_id": external_id,
                                "status": {"id": 1}, "team": [dict(m) for m in team], "followups": [], "solutions": [],
                                "sla_ttr": None, "category": None}
        return number

    author = "service-desk"

    def expire_tokens(self):
        self.token_n += 1

    def write(self, t, content, private=False, user="service-desk"):
        """A followup as `user` wrote it; the program's own are `service-desk`, the owner's another name."""
        t["followups"].append({"content": content, "is_private": private, "user": user, "user_id": 9 if user == "service-desk" else 7})

    def view(self, t):
        return {k: v for k, v in t.items() if k not in ("followups", "solutions", "validations")}

    def answer_approval(self, number, accepted=True):
        """The owner answers every approval asked on a change."""
        change = self.changes[number]
        for v in change["validations"]:
            v["status"] = 3 if accepted else 4
        change["global_validation"] = 3 if accepted else 4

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
            pair = (body["input"]["changes_id"], body["input"]["tickets_id"])
            if self.refuse_link or pair[0] not in self.changes or pair[1] not in self.tickets:
                return 400, ["ERROR_GLPI_ADD", "You don't have permission to perform this action."]
            self.links.append(pair)
            return 201, {"id": len(self.links), "message": ""}
        if path == "/Problem_Ticket" and method == "POST":
            pair = (body["input"]["problems_id"], body["input"]["tickets_id"])
            if self.refuse_problem_link or pair[0] not in self.problems or pair[1] not in self.tickets:
                return 400, ["ERROR_GLPI_ADD", "You don't have permission to perform this action."]
            self.problem_links.append(pair)
            return 201, {"id": len(self.problem_links), "message": ""}
        tied = re.fullmatch(r"/Ticket/(\d+)/Change_Ticket", path)
        if tied and method == "GET" and self.refuse_tied:
            return 400, ["ERROR", "no"]
        if tied and method == "GET":
            return 200, [{"id": n, "changes_id": change, "tickets_id": ticket}
                         for n, (change, ticket) in enumerate(self.links, 1) if ticket == int(tied.group(1))]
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

    def answer(self, method, path, query, body, raw_query):
        if path.startswith("/v1/"):
            return self.classic(method, path[3:], body, self.headers)
        if path == "/token":
            # a refused login is a 400 invalid_grant in GLPI 11.0.13
            return (200, {"access_token": f"t{self.token_n}", "expires_in": 3600}) if self.login_status == 200 else (self.login_status, {"error": "invalid_grant"})
        if self.headers.get("Authorization") != f"Bearer t{self.token_n}":
            return 400, {"status": "ERROR_INVALID_PARAMETER", "title": "Invalid OAuth token"}
        if path == "/Assistance/Change" and method == "POST":
            if self.refuse_change:
                return 400, {"title": "Bad request"}
            number, self.next_change = self.next_change, self.next_change + 1
            self.changes[number] = {"id": number, "name": body["name"], "content": body["content"], "external_id": None,
                                    "global_validation": 1, "validations": [], "is_deleted": False,
                                    "status": {"id": body.get("status", 1)}, "team": [], "followups": [], "solutions": [],
                                    "sla_ttr": None, "category": body.get("category"), "fields": body}
            return 201, {"id": number}
        if path == "/Assistance/Change" and method == "GET":   # filter=content=like=*text*, as the desk asks for a pull request's change
            wanted = re.fullmatch(r"content=like=\*(.*)\*", query.get("filter", ""))
            return 200, [self.view(c) for c in self.changes.values() if wanted and wanted.group(1) in str(c.get("content"))]
        found_change = re.fullmatch(r"/Assistance/Change/(\d+)(/.*)?", path)
        if found_change:
            t = self.changes.get(int(found_change.group(1)))
            return (404, None) if t is None else self.item(method, t, found_change.group(2) or "", body)
        if path == "/Assistance/Problem" and method == "POST":
            if self.refuse_problem:
                return 400, {"title": "Bad request"}
            number, self.next_problem = self.next_problem, self.next_problem + 1
            self.problems[number] = {"id": number, "name": body["name"], "content": body["content"], "external_id": None, "is_deleted": False,
                                     "status": {"id": 1}, "team": [], "followups": [], "solutions": [], "sla_ttr": None,
                                     "category": body.get("category"), "fields": body}
            return 201, {"id": number}
        found_problem = re.fullmatch(r"/Assistance/Problem/(\d+)(/.*)?", path)
        if found_problem:
            t = self.problems.get(int(found_problem.group(1)))
            return (404, None) if t is None else self.item(method, t, found_problem.group(2) or "", body)
        if path == "/Assistance/Ticket" and method == "POST":
            if self.refuse_create:
                return 400, {"title": "Bad request"}
            number = self.add(body["name"], body["content"], body.get("external_id"))
            self.tickets[number]["fields"] = body
            return 201, {"id": number}
        if path == "/Assistance/Ticket" and method == "GET":
            return 200, [self.view(t) for t in self.tickets.values() if self.matches(t, query.get("filter", ""))]
        found = re.fullmatch(r"/Assistance/Ticket/(\d+)(/.*)?", path)
        if not found:
            return 404, None
        t, tail = self.tickets.get(int(found.group(1))), found.group(2) or ""
        if t is None:
            return 404, None
        return self.item(method, t, tail, body)

    def item(self, method, t, tail, body):
        """What a ticket or a change answers at /<id> and below: the same for both."""
        if tail == "" and method == "GET":
            return (500, None) if t["id"] in self.fail_get else (200, self.view(t))
        if tail == "" and method == "PATCH":
            for key, value in body.items():
                t[key] = {"id": value} if key == "status" else value
            return 200, self.view(t)
        if tail == "/TeamMember":
            return self.team(method, t, body)
        if tail in ("/Timeline/Followup", "/Timeline"):
            if method == "POST":
                self.write(t, body["content"], body["is_private"], self.author)
                return 201, {"id": len(t["followups"]), "href": f"/Assistance/Ticket/{t['id']}/Timeline/Followup/{len(t['followups'])}"}
            # GLPI 11.0.13: each entry is {"type", "item": {..., "user": {"id", "name"}}}, in time order
            return 200, [{"type": "Followup", "item": {"id": n, "itemtype": "Ticket", "items_id": t["id"], "content": f["content"],
                                                        "is_private": f["is_private"], "user": {"id": f["user_id"], "name": f["user"]}}}
                         for n, f in enumerate(t["followups"], 1)] \
                + [{"type": "Solution", "item": {"id": n, "content": s.get("content"),   # the owner's own carries "user"
                                                 "user": {"id": 7 if s.get("user") else 9, "name": s.get("user") or "service-desk"}}}
                   for n, s in enumerate(t["solutions"], 1)]
        if tail == "/Timeline/Validation" and method == "GET":
            return 200, [{"type": "Validation", "item": dict(v)} for v in t.get("validations", [])]
        if tail == "/Timeline/Validation" and method == "POST":   # an approval is asked: GLPI's own verdict becomes "waiting"
            if self.refuse_ask:
                return 400, {"title": "Bad request"}
            t["validations"].append(dict(body, status=2))
            t["global_validation"] = 2
            return 201, {"id": len(t["validations"])}
        if tail == "/Timeline/Solution" and method == "POST":
            t["solutions"].append(body)
            t["status"] = {"id": 5}
            return 201, {"id": 1}
        return 404, None

    def team(self, method, t, body):
        member = {"type": body["type"], "id": body["id"], "role": body["role"]} if body else None
        if method == "GET":
            return 200, [dict(m, name="x", href="/x") for m in t["team"]]
        if method == "POST":
            if member in t["team"]:
                return 400, {"status": "ERROR_INVALID_PARAMETER"}     # GLPI refuses a member twice in one role
            t["team"].append(member)
            if member["role"] == "assigned":
                t["status"] = {"id": 2}
        else:
            if (member["type"], member["id"]) in self.stuck:
                return 400, {"status": "ERROR_INVALID_PARAMETER"}
            t["team"] = [m for m in t["team"] if m != member]
        return (201 if method == "POST" else 200), None

    def matches(self, t, expression):
        for part in filter(None, expression.split(";")):
            if part.startswith("external_id=="):
                if t["external_id"] != part.split("==", 1)[1]:
                    return False
            elif part.startswith("status.id!="):
                if t["status"]["id"] == int(part.split("!=", 1)[1]):
                    return False
        return True

    def groups(self, number):
        return sorted(m["id"] for m in self.tickets[number]["team"] if m["type"] == "Group")

    def users(self, number):
        """The users a ticket is assigned to."""
        return sorted(m["id"] for m in self.tickets[number]["team"] if m["type"] == "User" and m["role"] == "assigned")


class FakeGrafana(Server):
    """Silences, as Grafana's Alertmanager API answers them. `refuse_after` refuses the creates made after that many."""

    def __init__(self, token="gt"):
        super().__init__()
        self.token, self.silences, self.n, self.refuse_after = token, {}, 0, None

    def answer(self, method, path, query, body, raw_query):
        if self.headers.get("Authorization") != f"Bearer {self.token}":
            return 401, {"message": "unauthorised"}
        if path == "/api/alertmanager/grafana/api/v2/silences" and method == "POST":
            if self.refuse_after is not None and len(self.silences) >= self.refuse_after:
                return 400, {"message": "refused"}
            self.n += 1
            self.silences[f"s{self.n}"] = body
            return 200, {"silenceID": f"s{self.n}"}
        found = re.fullmatch(r"/api/alertmanager/grafana/api/v2/silence/(.+)", path)
        if found and method == "DELETE":
            if found.group(1) not in self.silences:
                return 404, {"message": "no such silence"}
            del self.silences[found.group(1)]
            return 200, {}
        return 404, None


class FakePrometheus(Server):
    """`series` is what the query returns: (labels, value) pairs, with `__name__` among the labels."""

    def __init__(self):
        super().__init__()
        self.series = []

    def answer(self, method, path, query, body, raw_query):
        if path != "/api/v1/query":
            return 404, None
        result = [{"metric": labels, "value": [1, value]} for labels, value in self.series]
        return 200, {"status": "success", "data": {"resultType": "vector", "result": result}}


class FakeEngine(Server):
    RUNBOOKS = [
        {"name": "restart-failed-unit", "alert": "systemd unit failed", "runbook": "restart-unit", "mode": "live",
         "description": "Restart a failed unit.", "hosts": ["themis", "moby"],
         "units": {"themis": ["pdns.service"], "moby": ["nginx.service"]}},
        {"name": "free-disk", "alert": "Root filesystem nearly full", "runbook": "free-disk", "mode": "live",
         "description": "Clear the apt cache.", "hosts": ["moby", "themis"], "units": {}},
        {"name": "engine-test", "alert": "Runbook engine test", "runbook": "noop", "mode": "live",
         "description": "Does nothing.", "hosts": ["lexie"], "units": {}},
        {"name": "restart-patched-services", "alert": "Patched but not running the patch", "runbook": "restart-services",
         "mode": "live", "description": "Restart what apt patched.", "hosts": ["moby", "themis", "lexie"], "units": {}},
        {"name": "restart-core-unit", "alert": "", "runbook": "restart-unit", "mode": "approval",
         "description": "Restart a core daemon, once approved.", "impact": "i", "backout": "b", "checks": "c",
         "hosts": ["themis", "moby"], "units": {"themis": ["dnsdist.service"], "moby": ["docker.service"]}},
        {"name": "reboot-guest", "alert": "", "runbook": "reboot", "mode": "approval",
         "description": "Reboot a container, once approved.", "impact": "i", "backout": "b", "checks": "c",
         "hosts": ["themis", "moby"], "units": {}},
    ]

    def __init__(self):
        super().__init__()
        self.outcome = "succeeded"
        self.by_host = {}
        self.on_run = None     # called as a run arrives, to see what the desk had done by then

    def answer(self, method, path, query, body, raw_query):
        if path == "/runbooks":
            return 200, {"runbooks": self.RUNBOOKS}
        if path == "/run":
            if self.on_run:
                self.on_run()
            return 200, {"outcome": self.by_host.get((body or {}).get("host"), self.outcome), "detail": "done", "id": "x"}
        return 404, None

    def runs(self):
        return [c[3] for c in self.to("/run")]


PLAN = {"verdict": "plan", "summary": "Make the backup alerts warnings.", "impact": "Fewer pushes at night.",
        "rollout": "1. Edit `grafana/alerts.yml`.\n2. Open a pull request; the runner applies it.",
        "backout": "Revert the pull request.", "checklist": "- The rule says warning.\n- A test alert is medium.",
        "files": "grafana/alerts.yml", "questions": "None.", "cost": 0.31, "file": "p.md"}


class FakeResponder(Server):
    def __init__(self):
        super().__init__()
        self.reply = {"verdict": "unsure", "report": "Nothing obvious.", "runbook": None, "cost": 0.05,
                      "file": "r.md", "proposed": False}
        self.plan = dict(PLAN)        # what /plan answers; None is a responder that refuses
        # What /implement answers: the plan's sections with a change beside them. `patch` is what the agent
        # changed, and `hands_over` whether responder-pr took it when the desk asked for a pull request.
        self.change = dict(PLAN, verdict="change", summary="The backup alerts are now warnings.", cost=0.9, stat="1 file(s), +1 -1")
        self.patch, self.hands_over = "--- a/grafana/alerts.yml\n+++ b/grafana/alerts.yml\n-severity: critical\n+severity: <warning>\n", True

    def answer(self, method, path, query, body, raw_query):
        if path == "/implement":
            if self.change is None:
                return 503, {"error": "the responder is busy"}
            wrote = self.change.get("verdict") == "change"
            return 200, dict(self.change, proposed=wrote and body["propose"] and self.hands_over,
                             diff=self.patch if wrote and not body["propose"] else "")
        if path == "/plan":
            return (503, {"error": "the responder is busy"}) if self.plan is None else (200, self.plan)
        return (200, self.reply) if path == "/investigate" else (404, None)


class FakeAnthropic(Server):
    """Answers from a list of (status, body) in order, then repeats the last."""

    def __init__(self):
        super().__init__()
        self.script = []

    def say(self, **answer):
        base = {"decision": "escalate", "runbook": "none", "unit": "none", "category": "Application",
                "summary": "A thing is wrong.", "reason": "Nothing offered fixes it."}
        self.script.append((200, self.wrap(dict(base, **answer))))

    def wrap(self, answer, stop="end_turn", text=None):
        return {"content": [{"type": "text", "text": text if text is not None else json.dumps(answer)}],
                "stop_reason": stop, "usage": {"input_tokens": 1000, "output_tokens": 100}}

    def answer(self, method, path, query, body, raw_query):
        if not self.script:
            return 500, {"error": "no script"}
        status, reply = self.script[0] if len(self.script) == 1 else self.script.pop(0)
        return status, reply


class FakeHome(Server):
    def answer(self, method, path, query, body, raw_query):
        return 200, {}


class FakeLoki(Server):
    def answer(self, method, path, query, body, raw_query):
        return 200, {"data": {"result": [{"values": [["1", "journal line one"]]}]}}


SERVICES = {
    "hosts": [{"name": "lenora"}, {"name": "router", "manual": "NetworkEquipment"},
              {"name": "themis", "runs_on": "lenora"}, {"name": "delphi", "runs_on": "lenora"},
              {"name": "moby", "runs_on": "lenora"}, {"name": "lexie", "runs_on": "lenora"},
              {"name": "prometheus", "runs_on": "lenora"}, {"name": "ruby", "inventory_name": "vps-5ca50660"}],
    "services": [
        {"key": "dns", "name": "DNS", "criticality": "critical", "hosts": ["themis"], "depends_on": ["router"],
         "jobs": ["dns"], "probes": ["internal"], "units": ["pdns.service"]},
        {"key": "router", "name": "Router", "criticality": "critical", "hosts": ["router"], "depends_on": [],
         "jobs": [], "probes": [], "units": []},
        {"key": "web", "name": "Web", "criticality": "medium", "hosts": ["moby"], "depends_on": ["dns"],
         "jobs": ["web"], "probes": ["web-probe"], "units": ["nginx.service"]},
        {"key": "desk", "name": "Service desk", "criticality": "medium", "hosts": ["lexie"], "depends_on": [],
         "jobs": [], "probes": [], "units": []},
        {"key": "security-patching", "name": "Security patching", "criticality": "high", "hosts": ["ruby"],
         "depends_on": [], "jobs": [], "probes": [], "units": []},
    ],
}
ALERTS = {"systemd unit failed": {"category": "Availability"}, "Host down": {"category": "Availability"},
          "Disk": {"category": "Capacity", "service": "web"}}
CRED = {"url": "", "client_id": "c", "client_secret": "s", "username": "service-desk", "password": "p",
        "groups": {"line1": 1, "line2": 2, "line3": 3}, "users": {"peet": 7}, "agent_user": 8, "category_alert": 9,
        "categories": {"Monitoring": 10, "Availability": 11, "Capacity": 12, "Application": 13, "Network": 14},
        "change_category": 15, "runbook_category": 16,
        "slas": {"Critical": 21, "High": 22, "Medium": 23, "Low": 24}, "request_type": 5}


PATCH_KEY = "patch-key-for-tests"


def default_series():
    """Up and probe series for a few hosts, a lab-wide DNS probe and a tunnel probe, as the scrape config makes them."""
    node = [({"__name__": "up", "job": "node", "instance": f"{h}.home:9100", "role": h}, "1")
            for h in ("lenora", "themis", "delphi", "moby", "lexie", "prometheus", "ruby")]
    probes = [({"__name__": "probe_success", "job": "blackbox", "kind": "dns", "family": "ipv4", "check": "internal",
                "service": "internal", "role": "prometheus", "instance": "internal.home"}, "1"),
              ({"__name__": "probe_success", "job": "blackbox", "kind": "http", "service": "web-probe", "role": "prometheus",
                "instance": "https://moby.home/"}, "1"),
              ({"__name__": "probe_success", "job": "blackbox", "kind": "tunnel", "family": "ipv4", "peer": "ruby",
                "role": "prometheus", "instance": "192.168.204.254"}, "1")]
    return node + probes


class World:
    """One desk with every peer faked."""

    def __init__(self, path=None, clock=None, cap=None, plans=None):
        self.glpi, self.engine, self.responder = FakeGlpi(), FakeEngine(), FakeResponder()
        self.anthropic, self.home, self.loki = FakeAnthropic(), FakeHome(), FakeLoki()
        self.grafana, self.prometheus = FakeGrafana(), FakePrometheus()
        self.prometheus.series = default_series()
        self.clock = clock or Clock()
        self.dir = tempfile.TemporaryDirectory()
        self.path = path or f"{self.dir.name}/desk.db"
        self.cap, self.plans = cap, plans
        self.desk = self.new_desk()

    def config(self):
        return {"db": self.path, "prom": f"{self.dir.name}/desk.prom", "glpi": dict(CRED, url=self.glpi.url),
                "services": SERVICES["services"], "hosts": SERVICES["hosts"], "alerts": ALERTS,
                "engine_url": self.engine.url, "engine_token": "e", "responder_url": self.responder.url,
                "responder_token": "r", "anthropic_url": self.anthropic.url, "l1_key": "k",
                "loki_url": self.loki.url, "ha_url": self.home.url + "/hook",
                "ticket_url": "https://itsm.example/front/ticket.form.php?id={id}", "investigations_per_day": self.cap,
                "change_url": "https://itsm.example/front/change.form.php?id={id}", "plans_per_day": self.plans,
                "problem_url": "https://itsm.example/front/problem.form.php?id={id}",
                "patch_key": PATCH_KEY, "grafana_url": self.grafana.url, "grafana_token": "gt",
                "prometheus_url": self.prometheus.url}

    def new_desk(self):
        return sd.Desk(self.config(), self.clock)

    def close(self):
        for server in (self.glpi, self.engine, self.responder, self.anthropic, self.home, self.loki, self.grafana, self.prometheus):
            server.stop()
        self.desk.db.close()
        self.dir.cleanup()

    # ---- driving it

    def send(self, *alerts):
        self.desk.spool({"alerts": list(alerts)})
        self.desk.tick()

    def run(self, seconds=0, step=30):
        """Let time pass, working the lines and the clock until nothing more happens."""
        for _ in range(max(1, seconds // step + 1)):
            self.settle()
            self.clock.advance(step if seconds else 0)
        self.settle()

    def settle(self):
        for _ in range(40):
            self.desk.tick()
            busy = self.desk.work("l1", self.desk.line1) | self.desk.work("l2", self.desk.line2) | self.desk.work("plan", self.desk.plan_step)
            self.desk.tick()
            if not busy:
                break

    def ticket(self, n=1):
        return self.desk.one("select * from tickets where id = ?", n)

    def stage(self, n=1):
        return self.ticket(n)["stage"]

    def notes(self, glpi_id=1, private=None):
        out = [f["content"] for f in self.glpi.tickets[glpi_id]["followups"]
               if private is None or f["is_private"] == private]
        return " | ".join(out)


def alert(title="systemd unit failed", host="moby", fp="f1", status="firing", severity="warning", **extra):
    labels = {"alertname": title, "severity": severity}
    if host:
        labels["instance"] = f"{host}.home:9100"
    labels.update(extra)
    if title == "systemd unit failed":
        labels.setdefault("name", "nginx.service")
    return {"status": status, "fingerprint": fp, "labels": labels,
            "annotations": {"summary": f"{title} on {host}", "description": "Details."}}
