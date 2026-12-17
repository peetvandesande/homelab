"""Filters for the install_files role: which files on a host differ from the repo.

`copy` asks the host about every file on its own, twice, even when none has changed.
install_files reads them all in one call, and these say which are left to copy. An item
is {dest, src, mode, owner, group}, or {dest, state: directory, mode, owner, group}.
"""
import hashlib
import os


def install_files_tree(repo, dest, trees):
    """Every directory and file under repo's trees, as items that go under dest."""
    items = []
    for tree in trees:
        root = os.path.join(repo, tree)
        if not os.path.isdir(root):
            raise ValueError(f"{root} is not a directory")
        for path, dirs, files in os.walk(root):
            dirs.sort()
            at = os.path.join(dest, os.path.relpath(path, repo))
            items.append({"dest": at, "state": "directory", "mode": "0755"})
            items += [{"src": os.path.join(path, name), "dest": os.path.join(at, name), "mode": "0644"}
                      for name in sorted(files)]
    return items


def install_files_differing(items, found, state):
    """The items of this state (file or directory) that the host's lines do not match.

    A line is type|mode|owner|group|sha256|path, as the role's first task prints it.
    """
    have = {}
    for line in found:
        *facts, path = line.split("|", 5)
        have[path] = facts
    differing = []
    for item in items:
        if item.get("state", "file") != state:
            continue
        digest = "-"
        if state == "file":
            with open(item["src"], "rb") as source:
                digest = hashlib.sha256(source.read()).hexdigest()
        mode = item.get("mode", "0755" if state == "directory" else "0644").lstrip("0")
        want = [state, mode, item.get("owner", "root"), item.get("group", "root"), digest]
        if have.get(item["dest"].rstrip("/")) != want:
            differing.append(item)
    return differing


class FilterModule:
    def filters(self):
        return {"install_files_tree": install_files_tree,
                "install_files_differing": install_files_differing}
