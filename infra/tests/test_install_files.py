import hashlib
import importlib.util
import pathlib
import tempfile
import unittest

PLUGIN = pathlib.Path(__file__).resolve().parents[1] / "ansible" / "filter_plugins" / "install_files.py"
spec = importlib.util.spec_from_file_location("install_files", PLUGIN)
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)


class InstallFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = pathlib.Path(tmp.name)
        (self.repo / "a" / "sub").mkdir(parents=True)
        (self.repo / "a" / "one").write_bytes(b"\xff binary\n")
        (self.repo / "a" / "sub" / "empty").write_bytes(b"")
        self.item = {"src": str(self.repo / "a" / "one"), "dest": "/d/one"}
        self.sum = hashlib.sha256(b"\xff binary\n").hexdigest()

    def differing(self, line, item=None, state="file"):
        return plugin.install_files_differing([item or self.item], [line] if line else [], state)

    def test_a_matching_file_is_left_alone(self):
        self.assertEqual(self.differing(f"file|644|root|root|{self.sum}|/d/one"), [])

    def test_any_difference_installs_it(self):
        for line in ("", f"file|600|root|root|{self.sum}|/d/one", f"file|644|peet|root|{self.sum}|/d/one",
                     f"file|644|root|docker|{self.sum}|/d/one", f"file|644|root|root|{'0' * 64}|/d/one",
                     "link|777|root|root|-|/d/one", "directory|755|root|root|-|/d/one"):
            self.assertEqual(self.differing(line), [self.item], line)

    def test_mode_owner_and_group_come_from_the_item(self):
        item = dict(self.item, mode="0750", owner="alloy", group="adm")
        self.assertEqual(self.differing(f"file|750|alloy|adm|{self.sum}|/d/one", item), [])

    def test_directories_are_kept_apart_from_files(self):
        item = {"dest": "/d/", "state": "directory", "mode": "0700"}
        self.assertEqual(self.differing("directory|700|root|root|-|/d", item, "directory"), [])
        self.assertEqual(self.differing("directory|755|root|root|-|/d", item, "directory"), [item])
        self.assertEqual(self.differing("", item, "file"), [])

    def test_a_path_may_hold_the_separator(self):
        item = dict(self.item, dest="/d/a|b")
        self.assertEqual(self.differing(f"file|644|root|root|{self.sum}|/d/a|b", item), [])

    def test_a_tree_lists_directories_before_what_is_in_them(self):
        items = plugin.install_files_tree(str(self.repo), "/d", ["a"])
        self.assertEqual([i["dest"] for i in items], ["/d/a", "/d/a/one", "/d/a/sub", "/d/a/sub/empty"])
        self.assertEqual([i.get("state", "file") for i in items], ["directory", "file", "directory", "file"])

    def test_a_missing_tree_is_an_error(self):
        with self.assertRaises(ValueError):
            plugin.install_files_tree(str(self.repo), "/d", ["gone"])


if __name__ == "__main__":
    unittest.main()
