"""Tests for the off-site script's lock renewal, maintenance order and dump checks. Run: python3 -m unittest discover -s offsite/tests"""
import datetime as dt
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import types
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "root/usr/local/sbin/offsite"
loader = importlib.machinery.SourceFileLoader("offsite", str(SCRIPT))
spec = importlib.util.spec_from_loader("offsite", loader)
offsite = importlib.util.module_from_spec(spec)
loader.exec_module(offsite)

NOW = dt.datetime.now(dt.timezone.utc)


class FakeBucket:
    """list_object_versions, get/put_object_retention, and compliance mode's one rule."""

    def __init__(self, objects):
        self.objects = objects  # (key, version, latest, size, days left)
        self.until = {(k, v): NOW + dt.timedelta(days=d) for k, v, _, _, d in objects}
        self.puts = []

    def get_paginator(self, _name):
        bucket = self

        class Pages:
            def paginate(self, **_):
                yield {"Versions": [{"Key": k, "VersionId": v, "IsLatest": latest, "Size": size,
                                     "LastModified": NOW} for k, v, latest, size, _ in bucket.objects],
                       "DeleteMarkers": [{"Key": "gone", "VersionId": "m", "LastModified": NOW}]}
        return Pages()

    def get_object_retention(self, Bucket, Key, VersionId):
        return {"Retention": {"Mode": "COMPLIANCE", "RetainUntilDate": self.until[(Key, VersionId)]}}

    def put_object_retention(self, Bucket, Key, VersionId, Retention):
        new = Retention["RetainUntilDate"]
        if new < self.until[(Key, VersionId)]:
            raise AssertionError("compliance mode refuses a shorter lock")
        self.until[(Key, VersionId)] = new
        self.puts.append(Key)


class Maintain(unittest.TestCase):
    def test_stale_locks_go_before_forget(self):
        calls = []
        saved = offsite.restic, offsite.s3_client, offsite.publish
        offsite.restic = lambda _env, *args, **_: calls.append(args[0])
        offsite.s3_client = lambda _env: (FakeBucket([("data/a", "1", True, 100, 85)]), "b")
        offsite.publish = lambda *_: None
        try:
            offsite.cmd_maintain({}, None)
        finally:
            offsite.restic, offsite.s3_client, offsite.publish = saved
        self.assertEqual(calls, ["unlock", "forget", "prune"])


class Backup(unittest.TestCase):
    def run_backup(self, *codes):
        """Runs cmd_backup with restic answering the file backup with codes, in turn."""
        codes, calls = list(codes), []

        def restic(_env, *args, **_):
            if args[0] == "snapshots":
                return types.SimpleNamespace(returncode=0, stdout="[]")
            calls.append(args)
            summary = {"message_type": "summary", "data_added": 1, "files_new": 1, "files_changed": 0,
                       "files_unmodified": 0, "total_bytes_processed": 1}
            return types.SimpleNamespace(returncode=codes.pop(0), stdout=json.dumps(summary))
        with tempfile.TemporaryDirectory() as d:
            job = pathlib.Path(d, "job.json")
            job.write_text(json.dumps({"paths": ["/"], "excludes": ["/tmp"]}))
            with mock.patch.multiple(offsite, JOB=job, restic=restic, publish=mock.DEFAULT) as m:
                try:
                    offsite.cmd_backup({}, None)
                finally:
                    self.published = m["publish"].called
        return calls

    def test_a_file_that_moved_is_retried_once(self):
        self.assertEqual(len(self.run_backup(3, 0)), 2)
        self.assertTrue(self.published)

    def test_still_unreadable_is_a_failure(self):
        with self.assertRaises(SystemExit):
            self.run_backup(3, 3)
        self.assertFalse(self.published)

    def test_other_failures_are_not_retried(self):
        with self.assertRaises(SystemExit):
            self.run_backup(1)


class Prepare(unittest.TestCase):
    def prepare(self, code):
        calls = []

        def restic(_env, *args, **_):
            calls.append(args[0])
            return types.SimpleNamespace(returncode=code if args[0] == "cat" else 0)
        with mock.patch.multiple(offsite, restic=restic, prepare_bucket=mock.DEFAULT,
                                 s3_client=lambda _env: (None, "b")):
            offsite.cmd_prepare({}, None)
        return calls

    def test_makes_a_repository_only_when_there_is_none(self):
        self.assertEqual(self.prepare(10), ["cat", "init"])
        self.assertEqual(self.prepare(0), ["cat"])
        with self.assertRaises(SystemExit):
            self.prepare(12)  # wrong password


class NewBucket(unittest.TestCase):
    def test_waits_for_several_good_answers_in_a_row(self):
        answers = [True, False, True, True, False] + [True] * 5
        offsite.wait_until_steady(lambda: answers.pop(0), pause=0)
        self.assertEqual(answers, [])

    def test_gives_up(self):
        with self.assertRaises(SystemExit):
            offsite.wait_until_steady(lambda: False, tries=3, pause=0)


class Address(unittest.TestCase):
    def load(self, repository):
        with tempfile.TemporaryDirectory() as d:
            env = pathlib.Path(d, "offsite.env")
            env.write_text(f"RESTIC_REPOSITORY='{repository}'\n")
            with mock.patch.object(offsite, "ENV", env):
                return offsite.load_env()["RESTIC_REPOSITORY"]

    def test_only_a_full_address(self):
        good = "s3:https://nbg1.your-objectstorage.com/bucket"
        self.assertEqual(self.load(good), good)
        for bad in ("bucket", "https://nbg1.your-objectstorage.com/bucket",
                    "s3:https://nbg1.your-objectstorage.com/"):
            with self.assertRaises(SystemExit):
                self.load(bad)


class Grouping(unittest.TestCase):
    def test_each_dump_is_kept_on_its_own(self):
        self.assertIn("paths", offsite.GROUP_BY.split(","))


class RenewLocks(unittest.TestCase):
    def test_renews_only_current_versions_running_short(self):
        bucket = FakeBucket([
            ("data/a", "1", True, 100, 10),    # current, nearly expired: renew
            ("data/b", "1", True, 200, 85),    # current, plenty left: leave
            ("data/c", "1", False, 300, 10),   # deleted by restic: let it expire
        ])
        stored, objects, soonest, failed = offsite.renew_locks(bucket, "b")
        self.assertEqual(failed, 0)
        self.assertEqual(bucket.puts, ["data/a"])
        self.assertEqual((stored, objects), (600, 3))
        self.assertGreater(bucket.until[("data/a", "1")], NOW + dt.timedelta(days=89))
        self.assertGreater(soonest, NOW + dt.timedelta(days=offsite.RENEW_DAYS))

    def test_every_current_version_ends_above_the_floor(self):
        bucket = FakeBucket([(f"k{d}", "1", True, 1, d) for d in range(0, 91, 5)])
        offsite.renew_locks(bucket, "b")
        floor = NOW + dt.timedelta(days=offsite.RENEW_DAYS)
        self.assertTrue(all(until >= floor for until in bucket.until.values()))


class Failures(unittest.TestCase):
    def test_one_failure_does_not_stop_the_rest(self):
        bucket = FakeBucket([("bad", "1", True, 1, 10), ("good", "1", True, 1, 10)])
        real = bucket.get_object_retention

        def flaky(Bucket, Key, VersionId):
            if Key == "bad":
                raise TimeoutError("GatewayTimeout")
            return real(Bucket=Bucket, Key=Key, VersionId=VersionId)
        bucket.get_object_retention = flaky
        *_, failed = offsite.renew_locks(bucket, "b")
        self.assertEqual((failed, bucket.puts), (1, ["good"]))


class Timestamps(unittest.TestCase):
    def test_nanoseconds_and_zones(self):
        self.assertEqual(offsite.whole_seconds("2026-11-10T10:00:00.123456789+01:00"),
                         int(dt.datetime(2026, 11, 10, 9, tzinfo=dt.timezone.utc).timestamp()))
        self.assertEqual(offsite.whole_seconds("2026-11-10T09:00:00Z"),
                         int(dt.datetime(2026, 11, 10, 9, tzinfo=dt.timezone.utc).timestamp()))

class DumpComplete(unittest.TestCase):
    def test_postgres_and_mariadb(self):
        self.assertTrue(offsite.dump_complete("...\n-- PostgreSQL database dump complete\n\n"))
        self.assertTrue(offsite.dump_complete("...\n-- Dump completed on 2026-11-13  3:30:01\n"))

    def test_truncated(self):
        self.assertFalse(offsite.dump_complete("INSERT INTO `glpi_tickets` VALUES (1,"))
        self.assertFalse(offsite.dump_complete("COPY public.oc_filecache"))


if __name__ == "__main__":
    unittest.main()
