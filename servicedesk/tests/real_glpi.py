"""Walks the real Desk class through a real GLPI 11.0.13. Not part of CI: it needs a container.

The `glpi` role builds GLPI in a Debian 13 + systemd container (stub certificate, `sd-dev-host`); the
service-desk OAuth client only answers lexie's address, so give the container 192.168.8.24 on `lo`, point
`glpi.home` at it in /etc/hosts, copy `servicedesk/` to /w/servicedesk, and run, inside the container:

    SSL_CERT_FILE=/etc/homelab-tls/root_ca.crt python3 /w/servicedesk/tests/real_glpi.py

Every peer except GLPI is a local fake from fakes.py, and Anthropic is never called. The shapes this
found are in fakes.py (`FakeGlpi`), so the unit tests keep them.
"""
import json
import sys
import time

from fakes import Clock, World, alert, sd

failures = []
RUN = str(int(time.time()))   # a fresh fingerprint each run, so an earlier run's tickets are not adopted


def check(label, ok, got=""):
    print(("  PASS  " if ok else "  FAIL  ") + label + ("" if ok else f"   got: {got}"))
    if not ok:
        failures.append(label)


def owner_client():
    """The other account, standing in for the owner writing in the UI."""
    with open("/etc/glpi-homelab/oauth-homelab-automation.json") as f:
        oauth = json.load(f)
    with open("/etc/glpi-homelab/automation-password") as f:
        password = f.read().strip()
    cred = {"url": "https://127.0.0.1/api.php", "client_id": oauth["client_id"], "client_secret": oauth["client_secret"],
            "username": "homelab-automation", "password": password}
    return sd.Glpi(cred, time.time)


w = World(clock=Clock(time.time()))
with open("/etc/glpi-homelab/service-desk.json") as f:
    real = json.load(f)
cfg = dict(w.config(), glpi=real)
w.desk = sd.Desk(cfg, w.clock)
d, g, owner = w.desk, w.desk.glpi, owner_client()
cfg_cat = real["categories"]


def raw(number):
    return g.get(number)


def texts(number):
    return " | ".join(e["item"].get("content", "") for e in g.timeline(number) if e["type"] == "Followup")


def members(number):
    return members_of(number, "Ticket")


def members_of(number, itemtype):
    return sorted((m["type"], m["id"]) for m in g.team(number, itemtype))


print("== a ticket is made, with its service level, category and fields")
w.anthropic.say()
w.send(alert(name="x.service", fp=f"real1-{RUN}", severity="warning"))
w.run(130)
t = w.ticket()
check("the ticket has a GLPI number", bool(t and t["glpi_id"]), t and dict(t))
n = t["glpi_id"]
got = raw(n)
check("name", got["name"] == "systemd unit failed – moby", got["name"])
check("external id", got["external_id"] == f"grafana:real1-{RUN}", got["external_id"])
check("category from alerts.json", got["category"]["id"] == cfg_cat["Availability"], got["category"])
check("request type Monitoring", got["request_type"]["id"] == real["request_type"], got["request_type"])
check("the service level is on it", (got.get("sla_ttr") or {}).get("id") == real["slas"]["Low"], got.get("sla_ttr"))
check("service and host lines", "Service: Web" in got["content"] and "Host: moby" in got["content"], got["content"])
check("found again by external id", [int(x["id"]) for x in g.find_open(f"grafana:real1-{RUN}")] == [n])

g.token = "junk"          # a token GLPI no longer accepts: it answers 400, and the desk logs in again
check("a refused token is replaced", g.get(n)["id"] == n)
real_login = dict(real, password="wrong")
try:
    sd.Glpi(real_login, w.clock).login()
    check("a wrong password is an outage, not a refusal", False)
except sd.Unreachable:
    check("a wrong password is an outage, not a refusal", True)

print("== lines show as groups, and a DELETE with a body moves them")
check("it has gone through all three lines and ends on line 3 and the owner",
      members(n) == [("Group", real["groups"]["line3"]), ("User", real["users"]["peet"])], members(n))
for line in (1, 2):
    d.do_set_line(w.ticket(), {"line": line})
    got_members = members(n)
    check(f"line {line} is the AI group, with the owner still on", ("Group", real["groups"][f"line{line}"]) in got_members
          and ("Group", real["groups"]["line3"]) in got_members and
          not any(m == ("Group", real["groups"][f"line{3 - line}"]) for m in got_members), got_members)
d.do_set_line(w.ticket(), {"line": 3})

print("== followups, public and private, escaped and with line breaks")
d.glpi.followup(n, sd.esc("public <b>x</b>\nsecond line"), False)
d.glpi.followup(n, sd.esc("private note"), True)
entries = [e for e in g.timeline(n) if e["type"] == "Followup"]
mine = {e["item"]["content"]: e["item"] for e in entries}
check("public and private are kept apart",
      mine["public &lt;b&gt;x&lt;/b&gt;<br>second line"]["is_private"] is False and mine["private note"]["is_private"] is True, list(mine))
check("the author is named", all(e["item"]["user"]["name"] == "service-desk" for e in entries), entries[0]["item"].get("user"))
check("nobody else has written", g.written_by_others(n) is False)

print("== the owner writes: a resolve leaves the ticket open")
owner.followup(n, "<p>looking at it</p>", False)
check("the owner's followup is seen by its author", g.written_by_others(n) is True)
w.send(alert(name="x.service", fp=f"real1-{RUN}", status="resolved"))
w.run(60)
check("left open with a note", raw(n)["status"]["id"] != 5 and "left the ticket open" in texts(n), raw(n)["status"])

print("== no one has written: a resolve on line 3 solves it")
w.anthropic.say()
w.clock.advance(700)      # past the 10-minute window, so it is a ticket of its own
w.send(alert(name="y.service", fp=f"real2-{RUN}", host="themis"))
w.run(130)
n2 = w.ticket(2)["glpi_id"]
w.send(alert(name="y.service", fp=f"real2-{RUN}", host="themis", status="resolved"))
w.run(60)
check("solved", raw(n2)["status"]["id"] == 5, raw(n2)["status"])
check("with a solution", any(e["type"] == "Solution" for e in g.timeline(n2)))

print("== pending is respected")
w.clock.advance(700)
w.send(alert(name="z.service", fp=f"real3-{RUN}", host="themis"))
w.run(130)
n3 = w.ticket(3)["glpi_id"]
owner.patch(n3, {"status": 4})
check("status 4 is pending", raw(n3)["status"]["id"] == 4)
w.send(alert(name="z.service", fp=f"real3-{RUN}", host="themis", status="resolved"))
w.run(60)
check("left pending", raw(n3)["status"]["id"] == 4, raw(n3)["status"])

print("== a rule solves at line 1 and the same alert reopens it one line higher")
w.clock.advance(700)
w.send(alert(fp=f"real4-{RUN}"))
w.run(130)
n4 = w.ticket(4)["glpi_id"]
check("the rule ran and line 1 is waiting", w.stage(4) == "l1_wait" and members(n4) == [("Group", real["groups"]["line1"])], (w.stage(4), members(n4)))
w.send(alert(fp=f"real4-{RUN}", status="resolved"))
w.run(60)
check("solved", raw(n4)["status"]["id"] == 5 and w.stage(4) == "solved", raw(n4)["status"])
w.clock.advance(3600)
w.send(alert(fp=f"real4-{RUN}"))
w.run(130)
check("reopened, not duplicated", len(g.find_open("grafana:real4")) == 1)
check("started on line 2 and went on", w.stage(4) in ("l2", "l3") and raw(n4)["status"]["id"] in (2, 3, 1), (w.stage(4), raw(n4)["status"]))

print("== a hand-opened ticket is adopted, categorised, investigated and sent to line 3, never solved")
d.tick()
hand = owner.create({"name": "Printer prints blank pages", "content": "<p>since yesterday</p>", "category": real["category_alert"],
                     "request_type": real["request_type"], "type": 1, "entity": 0})
w.anthropic.script[:] = []
w.anthropic.say(category="Network", summary="A printer problem.")
w.responder.reply = dict(w.responder.reply, verdict="no-action", report="Looks like the toner.")
w.clock.advance(70)
w.run(300)
row = d.one("select * from tickets where glpi_id = ?", hand)
check("adopted", row is not None and row["kind"] == "other", row and dict(row))
check("on line 3 with the owner", members(hand) == [("Group", real["groups"]["line3"]), ("User", real["users"]["peet"])], members(hand))
check("its category was set", raw(hand)["category"]["id"] == cfg_cat["Network"], raw(hand)["category"])
check("not solved", raw(hand)["status"]["id"] != 5)

print("== the owner gives it to Line 2")
owner.add_member(hand, "Group", real["groups"]["line2"])
w.responder.reply = dict(w.responder.reply, report="Second look: still the toner.")
w.clock.advance(70)
w.run(300)
check("line 2 ran again and the ticket is back on line 3", d.one("select stage from tickets where glpi_id = ?", hand)["stage"] == "l3"
      and len(w.responder.to("/investigate")) >= 2, d.one("select stage from tickets where glpi_id = ?", hand)["stage"])

print("== HTML and newlines from an alert are shown, not run")
evil = alert(name="q.service", fp=f"real5-{RUN}", host="lexie")
evil["annotations"] = {"summary": "<script>alert(1)</script> & more", "description": "line one\nline two <img src=x>"}
w.anthropic.say()
w.send(evil)
w.clock.advance(700)
w.run(130)
body = raw(w.ticket(d.one("select max(id) as id from tickets")["id"])["glpi_id"])["content"]
check("no live markup from the alert", "<script>" not in body and "<img" not in body, body)
check("entities and line text kept", "&lt;script&gt;" in body and "line one" in body, body)

print("== a standard change: opened, noted, closed and verified; then a failed one goes to Review")
# The role adds the change category to glpi.json; without it the desk refuses to open a window, and this says so.
check("glpi.json names the change category", "change_category" in real, sorted(real))
if "change_category" in real:
    code, body = d.open_change({"host": "moby", "packages": ["openssl"], "reboot_allowed": False, "reason": f"real {RUN}"})
    check("a window opens", code == 200, (code, body))
    if code == 200:
        gid = body["change"]
        change = g.get(gid, "Change")
        check("the change is Testing, in the category, and named for the host",
              change["status"]["id"] == 11 and change["category"]["id"] == real["change_category"] and change["name"] == "Security patching – moby",
              (change["status"], change["category"], change["name"]))
        check("its description has the plan and the service line", "Backout:" in change["content"] and "Service: Security patching" in change["content"],
              change["content"][:200])
        check("the note is accepted", d.note_change({"host": "moby", "change": gid, "text": f"note {RUN}"}) == (200, {}))
        check("the close is accepted, and verifies", d.close_change({"host": "moby", "change": gid, "outcome": "succeeded",
                                                                       "detail": "real"}) == (200, {"state": "verifying"}))
        w.clock.advance(sd.CLOSE_SETTLE + 1)
        d.tick()
        check("once the series are back, the change is Closed", g.get(gid, "Change")["status"]["id"] == 6,
              g.get(gid, "Change")["status"])
        check("its followups are there", "Result: succeeded" in " | ".join(e["item"].get("content", "")
                                                                         for e in g.timeline(gid, "Change") if e["type"] == "Followup"))
        w.clock.advance(2 * 3600)   # past the twelve-hour refusal, so a failed window does not block this one
    code, body = d.open_change({"host": "themis", "packages": [], "reboot_allowed": False, "reason": f"real fail {RUN}"})
    check("a second host opens after a closed window", code == 200, (code, body))
    if code == 200:
        d.close_change({"host": "themis", "change": body["change"], "outcome": "failed", "detail": "real"})
        d.tick()
        failed = g.get(body["change"], "Change")
        check("a failed change is in Review", failed["status"]["id"] == 8, failed["status"])
        check("and assigned to line 3", ("Group", real["groups"]["line3"]) in members_of(body["change"], "Change"),
              members_of(body["change"], "Change"))

print()
print(f"{len(failures)} failure(s)" if failures else "all ok")
sys.exit(1 if failures else 0)
