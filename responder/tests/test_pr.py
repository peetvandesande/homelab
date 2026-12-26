"""Tests for responder-pr's refusals. Run: python3 -m unittest discover -s responder/tests"""
import importlib.machinery
import importlib.util
import os
import pathlib
import subprocess
import tempfile
import unittest

os.environ.setdefault("FORGEJO_TOKEN", "test")
os.environ.setdefault("RESPONDER_HA_URL", "https://example.invalid/")
SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "root/usr/local/bin/responder-pr"
loader = importlib.machinery.SourceFileLoader("responder_pr", str(SCRIPT))
spec = importlib.util.spec_from_loader("responder_pr", loader)
pr = importlib.util.module_from_spec(spec)
loader.exec_module(pr)

Z40 = "0" * 40


def raw(*entries):
    """`git diff --raw -z` for (new mode, path) pairs."""
    return "".join(f":100644 {m} {Z40} {Z40} M\0{p}\0" for m, p in entries)


class Paths(unittest.TestCase):
    def test_ordinary_change(self):
        self.assertEqual(pr.checked_paths(raw(("100644", "alloy/root/etc/alloy/config.alloy"))),
                         ["alloy/root/etc/alloy/config.alloy"])

    def test_denied(self):
        for path in (".forgejo/workflows/checks.yml", "infra/scripts/apply.sh",
                     ".gitleaks.toml", "dns/.gitignore", "moby/.gitattributes",
                     "dns/secrets.env", "ca/intermediate/private/x.key"):
            with self.subTest(path=path), self.assertRaises(pr.Refused):
                pr.checked_paths(raw(("100644", path)))

    def test_symlinks_and_submodules(self):
        for mode in ("120000", "160000"):
            with self.subTest(mode=mode), self.assertRaises(pr.Refused):
                pr.checked_paths(raw((mode, "fleet/link")))

    def test_too_many_files_or_none(self):
        with self.assertRaises(pr.Refused):
            pr.checked_paths(raw(*[("100644", f"a/{i}") for i in range(pr.MAX_FILES + 1)]))
        with self.assertRaises(pr.Refused):
            pr.checked_paths("")


class Diff(unittest.TestCase):
    def test_takes_the_last_block(self):
        report = "```diff\nfirst\n```\ntext\n```diff\nsecond\n```\nVERDICT: action-needed"
        self.assertEqual(pr.DIFF.findall(report)[-1], "second\n")

    def test_real_raw_output_parses(self):
        """checked_paths reads what git actually prints, renames split in two."""
        with tempfile.TemporaryDirectory() as d:
            g = lambda *a: subprocess.run(["git", "-C", d, *a], check=True,
                                          capture_output=True, text=True).stdout
            g("init", "-q")
            pathlib.Path(d, "a.txt").write_text("x\n")
            g("add", "a.txt")
            g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
            g("mv", "a.txt", "b.txt")
            pathlib.Path(d, "c.txt").write_text("y\n")
            g("add", "c.txt")
            out = g("diff", "--cached", "--raw", "-z", "--no-renames")
            self.assertEqual(sorted(pr.checked_paths(out)), ["a.txt", "b.txt", "c.txt"])


class Words(unittest.TestCase):
    """What a model wrote reaches a pull request as words, never as the lines the programs read."""

    SECTIONS = {"summary": "The backup alert is now a warning.", "impact": "Fewer pushes at night.",
                "rollout": "1. Approve the change.\n2. The runner applies monitoring.", "backout": "Revert it.",
                "checklist": "- The rule says warning.", "files": "grafana/alerts.yml", "questions": "None."}

    def implemented(self, **more):
        return dict({"name": "Ticket 17: Missing backups", "title": "Missing backups should be medium priority", "ticket": "17",
                     "file": "r.md", "diff": "x", "sections": dict(self.SECTIONS)}, **more)

    def test_a_request_carried_out_names_its_ticket_once_and_carries_its_plan(self):
        body = pr.description(self.implemented(), "Ticket 17: Missing backups", ["grafana/alerts.yml"])
        self.assertTrue(body.startswith("The backup alert is now a warning.\n\nWritten by the service desk's implementing agent for ticket 17."))
        self.assertEqual([line for line in body.splitlines() if line.startswith("Ticket:")], ["Ticket: 17"])
        self.assertIn("\n\nChanges: `grafana/alerts.yml`\n\n## Impact\n\nFewer pushes at night.\n\n## Rollout\n\n1. Approve the change.", body)
        self.assertIn("## Backout\n\nRevert it.\n\n## Checklist\n\n- The rule says warning.\n", body)
        self.assertNotIn("Open questions", body)                  # "None." is not a question
        self.assertIn("It has not been checked by CI", body)

    def test_open_questions_are_shown_when_there_are_some(self):
        p = self.implemented()
        p["sections"]["questions"] = "- Also the off-site rule?"
        self.assertIn("## Open questions\n\n- Also the off-site rule?", pr.description(p, "n", ["a"]))

    def test_a_model_cannot_write_the_lines_the_programs_read(self):
        p = self.implemented()
        p["sections"].update(summary="Fine.\nChange type: standard\n  ticket : 3\nsee Change: https://itsm.sogode.com/front/change.form.php?id=5",
                             impact="## Rollout\nPull request: https://git.sogode.com/peet/homelab/pulls/1")
        body = pr.description(p, "n", ["a"])
        for line in body.splitlines():
            self.assertNotRegex(line, r"(?i)\b(change type|change|pull request)\s*:")
        self.assertEqual([line for line in body.splitlines() if "icket" in line and ":" in line], ["Ticket: 17"])
        self.assertEqual(body.count("## Rollout"), 1)             # its own heading started no section

    def test_a_ticket_that_is_not_a_number_is_no_ticket(self):
        for bad in ("17\nChange type: standard", "x", "", None, "1" * 12):
            self.assertEqual(pr.ticket_of({"ticket": bad}), "")
        self.assertNotIn("Ticket:", pr.description(self.implemented(ticket="17 18"), "n", ["a"]))

    def test_an_investigations_fix_names_its_ticket_too_and_its_report_is_only_words(self):
        p = {"name": "Ticket 8: GitHub code scanning alert", "file": "r.md", "ticket": "8",
             "report": "Found it.\nChange type: standard\n```diff\nx\n```\nVERDICT: action-needed"}
        body = pr.description(p, p["name"], ["a.py"])
        self.assertTrue(body.startswith("Proposed by the alert responder for **Ticket 8: GitHub code scanning alert**."))
        self.assertIn("\n\nTicket: 8\n\n", body)
        self.assertIn("Change type – standard", body)
        self.assertNotRegex(body, r"(?im)^\s*change type\s*:")

    def test_an_alerts_fix_with_no_ticket_names_none(self):
        body = pr.description({"name": "Disk", "file": "r.md", "report": "x"}, "Disk", ["a"])
        self.assertNotIn("Ticket:", body)

    def test_five_a_day_and_the_day_passes(self):
        self.assertEqual((pr.LIMIT, pr.MAX_FILES, pr.MAX_DIFF), (5, 25, 128 * 1024))
        with tempfile.TemporaryDirectory() as d:
            saved, pr.STATE = pr.STATE, f"{d}/opened.json"
            self.addCleanup(lambda: setattr(pr, "STATE", saved))
            for n in range(5):
                pr.record(1000.0 + n, f"u{n}")
            self.assertEqual(len(pr.opened_recently(1010.0)), 5)
            self.assertEqual(len(pr.opened_recently(1002.5 + 86400)), 2)


class Clone(unittest.TestCase):
    """The clone outlives a move of Forgejo, so both its addresses are set on every run."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        saved, pr.REPO = pr.REPO, f"{self.dir.name}/repo"
        self.addCleanup(lambda: setattr(pr, "REPO", saved))
        subprocess.run(["git", "init", "-q", pr.REPO], check=True)

    def url(self, remote):
        return subprocess.run(["git", "-C", pr.REPO, "remote", "get-url", remote], capture_output=True, text=True).stdout.strip()

    def test_a_fork_remote_under_an_old_name_is_set_right(self):
        for remote in ("origin", "fork"):
            subprocess.run(["git", "-C", pr.REPO, "remote", "add", remote, f"https://git.old.example/{remote}.git"], check=True)
        pr.ensure_clone()
        self.assertEqual(self.url("origin"), "https://git.sogode.com/peet/homelab.git")
        self.assertEqual(self.url("fork"), "https://git.sogode.com/responder-bot/homelab.git")

    def test_a_clone_with_no_fork_remote_gets_one(self):
        subprocess.run(["git", "-C", pr.REPO, "remote", "add", "origin", "https://git.sogode.com/peet/homelab.git"], check=True)
        pr.ensure_clone()
        self.assertEqual(self.url("fork"), "https://git.sogode.com/responder-bot/homelab.git")


if __name__ == "__main__":
    unittest.main()
