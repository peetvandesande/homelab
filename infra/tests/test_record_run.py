"""The last task of a person-run playbook, run for real against this machine with a stand-in
for action-log: a whole run is recorded, and a partial one, a dry one and the runner's are not.
Skipped where Ansible is not installed."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

TASKS = pathlib.Path(__file__).resolve().parents[1] / "ansible" / "tasks" / "record-run.yml"

STUB = """import json, os, sys
with open({out!r}, "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "commit": os.environ.get("ACTION_COMMIT"),
                        "trigger": os.environ.get("ACTION_TRIGGER")}}) + "\\n")
"""

PLAY = """- name: Record the run
  hosts: localhost
  connection: local
  gather_facts: false
  tasks:
    - name: Record this run
      ansible.builtin.import_tasks: {tasks}
      vars:
        record_run_playbook: ci
"""


@unittest.skipUnless(shutil.which("ansible-playbook") and shutil.which("git"), "needs ansible-playbook and git")
class RecordRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name).resolve()
        self.out = self.root / "recorded"
        (self.root / "ansible").mkdir()
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "action-log").write_text(STUB.format(out=str(self.out)))
        (self.root / "ansible" / "play.yml").write_text(PLAY.format(tasks=TASKS))
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "a checkout")
        self.head = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout

    def run_play(self, *args, env=None):
        environ = {k: v for k, v in os.environ.items() if k != "HOMELAB_APPLY_ON_MERGE" and not k.startswith("ANSIBLE_")}
        environ.update(env or {}, ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_PYTHON_INTERPRETER="auto_silent")
        done = subprocess.run(["ansible-playbook", "-i", "localhost,", str(self.root / "ansible" / "play.yml"), *args],
                              capture_output=True, text=True, env=environ, cwd=self.root, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return [json.loads(line) for line in self.out.read_text().splitlines()] if self.out.exists() else []

    def test_a_whole_run_is_recorded_with_its_commit(self):
        (entry,) = self.run_play()
        self.assertEqual(entry["argv"], ["record", "--action", "person-run:ci", "--targets", "localhost", "--detail", "clean", "succeeded"])
        self.assertEqual(entry["commit"], self.head)
        self.assertIn("ci.yml", entry["trigger"])

    def test_a_checkout_with_changes_of_its_own_says_so(self):
        (self.root / "ansible" / "play.yml").write_text(PLAY.format(tasks=TASKS) + "# edited\n")
        (entry,) = self.run_play()
        self.assertEqual(entry["argv"][-2], "uncommitted")

    def test_a_run_limited_by_tags_is_not(self):
        self.assertEqual(self.run_play("--tags", "certificates"), [])
        self.assertEqual(self.run_play("--skip-tags", "certificates"), [])

    def test_a_dry_run_is_not(self):
        self.assertEqual(self.run_play("--check"), [])

    def test_the_runner_is_not(self):
        self.assertEqual(self.run_play(env={"HOMELAB_APPLY_ON_MERGE": "1"}), [])


if __name__ == "__main__":
    unittest.main()
