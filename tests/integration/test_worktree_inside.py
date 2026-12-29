"""#263: a worktree is kept while another one lies inside it.

Every test runs through the CLI against real Git, the fake GitHub, and the
fake Herdr.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from magi_squad.initialization import shown
from tests.forge_support import ForgeFixture

SECOND = "value = 1\nsecond = 20\nthird = 3\n"
# The Herdr calls that change something in a session.
CHANGES = (["worktree", "open"], ["worktree", "remove"], ["agent", "start"],
           ["workspace", "close"], ["agent", "prompt"])


class CheckoutTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.f = ForgeFixture()
        self.addCleanup(self.f.close)
        self.f.initialize()
        self.head = self.f.candidate()
        self.f.create_pr()

    def launch(self, expected: int = 0) -> dict:
        return self.f.cli("reviewer", "launch", "--pr", "1",
                          expected=expected)

    def close(self, expected: int = 0) -> dict:
        return self.f.cli("reviewer", "close", "--pr", "1",
                          expected=expected)

    def review_worktree(self, command: str, expected: int = 0) -> dict:
        return self.f.cli("review-worktree", command, "--pr", "1", "--head",
                          self.head, expected=expected)

    def finish(self, command: str, expected: int) -> dict:
        """The result of ``pr merge`` or ``pr cleanup``, which print it also
        when they exit 3."""
        result = self.f.run([
            sys.executable, "-m", "magi_squad", "pr", command, "--as",
            "implementer", "--pr", "1", "--json"])
        self.assertEqual(result.returncode, expected, result.stderr)
        return json.loads(result.stdout)

    def last_step(self, result: dict, step: str) -> str:
        """The detail of the cleanup step that failed."""
        self.assertEqual(
            [s["ok"] for s in result["cleanup"]],
            [True] * (len(result["cleanup"]) - 1) + [False])
        self.assertEqual(result["cleanup"][-1]["step"], step)
        return result["cleanup"][-1]["detail"]

    def workspaces(self) -> list[str]:
        return [w["label"] for w in self.f.herdr_model()["workspaces"]]

    def listed(self, path: Path) -> bool:
        """Whether Git has the worktree, compared byte for byte."""
        listing = subprocess.run(
            ["git", "worktree", "list", "--porcelain", "-z"], shell=False,
            cwd=self.f.repo, env=self.f.env, capture_output=True, check=True)
        return b"worktree " + os.fsencode(path) in listing.stdout.split(b"\0")

    def assert_holds(self, message: str, outer: Path, *inner: Path) -> None:
        self.assertIn(
            f"{outer} holds another worktree and is not removed: "
            + ", ".join(shown(str(path)) for path in inner), message)


class WorktreeInsideTests(CheckoutTestCase):
    def inner(self, path: Path, *, locked: bool = False) -> Path:
        """A worktree of this repository at ``path``; a locked one also
        holds a file that Git does not have."""
        self.f.git("worktree", "add", "-q", "--detach", str(path), "HEAD")
        if locked:
            (path / "unsaved.txt").write_text("draft", encoding="utf-8")
            self.f.git("worktree", "lock", str(path))
        return path

    def take_away(self, inner: Path) -> None:
        self.f.git("worktree", "unlock", str(inner))
        self.f.git("worktree", "remove", "--force", str(inner))

    def assert_kept(self, outer: Path, inner: Path) -> None:
        self.assertEqual((inner / "unsaved.txt").read_text(encoding="utf-8"),
                         "draft")
        self.assertTrue((outer / "example.py").exists())
        self.assertTrue(self.listed(outer))
        self.assertTrue(self.listed(inner))

    def unregister(self) -> None:
        """Herdr no longer registers the workspace as a worktree."""
        model = self.f.herdr_model()
        for workspace in model["workspaces"]:
            workspace["worktree"] = None
        self.f.save_herdr(model)

    def changing(self) -> list[list[str]]:
        return [c for c in self.f.herdr_model()["calls"]
                if c[:2] in CHANGES and "--help" not in c]

    def test_reviewer_close_keeps_both_until_the_inner_one_is_gone(
        self,
    ) -> None:
        for registered in (True, False):
            with self.subTest(registered=registered):
                launched = self.launch()
                outer = Path(launched["worktree"])
                inner = self.inner(outer / "inner", locked=True)
                if not registered:
                    self.unregister()
                before = self.changing()
                self.assert_holds(self.close(expected=3)["error"],
                                  outer, inner)
                self.assert_kept(outer, inner)
                self.assertEqual(self.changing(), before)
                self.assertEqual(self.workspaces(), [launched["name"]])
                self.take_away(inner)
                self.assertEqual(self.close()["removed"], str(outer))
                self.assertFalse(outer.exists())
                self.assertEqual(self.workspaces(), [])

    def test_review_worktree_remove_keeps_both(self) -> None:
        outer = Path(self.review_worktree("create")["path"])
        inner = self.inner(outer / "inner", locked=True)
        self.assert_holds(
            self.review_worktree("remove", expected=3)["error"],
            outer, inner)
        self.assert_kept(outer, inner)
        # Without a workspace in the record, ``reviewer close`` refuses too.
        self.assert_holds(self.close(expected=3)["error"], outer, inner)
        self.assert_kept(outer, inner)
        self.take_away(inner)
        self.review_worktree("remove")
        self.assertFalse(outer.exists())

    def test_a_name_with_unusual_bytes_is_read_as_it_is(self) -> None:
        # Read as text, a carriage return becomes a line feed and an invalid
        # byte a replacement character, and that folder does not exist.
        launched = self.launch()
        outer = Path(launched["worktree"])
        before = self.f.herdr_model()
        for name in (b"fold\rer", b"fold\xffer"):
            folder = outer / os.fsdecode(name)
            try:
                folder.mkdir()
            except OSError:
                self.assertNotIn(b"\r", name)
                continue  # macOS takes no name that is not valid UTF-8.
            with self.subTest(name=name):
                inner = self.inner(folder / "inner", locked=True)
                for error in (self.review_worktree("remove", expected=3),
                              self.close(expected=3)):
                    self.assert_holds(error["error"], outer, inner)
                    self.assert_kept(outer, inner)
                after = self.f.herdr_model()
                for key in ("workspaces", "tabs", "panes", "agents"):
                    self.assertEqual(after[key], before[key])
                self.take_away(inner)
        self.assertEqual(self.close()["removed"], str(outer))

    def test_a_launch_for_a_new_head_lists_the_reviewer_as_retained(
        self,
    ) -> None:
        for registered in (True, False):
            with self.subTest(registered=registered):
                first = self.launch()
                outer = Path(first["worktree"])
                inner = self.inner(outer / "inner", locked=True)
                if not registered:
                    self.unregister()
                self.f.push(SECOND if registered else SECOND + "a = 1\n")
                second = self.launch()
                self.assertEqual(second["closed"], [])
                self.assertEqual([e["name"] for e in second["retained"]],
                                 [first["name"]])
                self.assert_holds(second["retained"][0]["reason"],
                                  outer, inner)
                self.assert_kept(outer, inner)
                self.assertEqual(sorted(self.workspaces()),
                                 sorted((first["name"], second["name"])))
                self.take_away(inner)
                self.f.cli("reviewer", "close", "--pr", "1", "--head",
                           first["target"]["head"])
                self.close()

    def test_a_merge_keeps_the_review_checkout(self) -> None:
        launched = self.launch()
        outer = Path(launched["worktree"])
        inner = self.inner(outer / "inner", locked=True)
        self.f.review("approved")
        result = self.finish("merge", 3)
        self.assert_holds(self.last_step(result, "review worktree"),
                          outer, inner)
        self.assert_kept(outer, inner)
        self.assertEqual(self.workspaces(), [launched["name"]])
        self.take_away(inner)
        self.finish("cleanup", 0)
        self.assertFalse(outer.exists())

    def test_a_merge_keeps_the_implementation_worktree(self) -> None:
        with (self.f.repo / ".git/info/exclude").open("a") as stream:
            stream.write("\n**/.claude/worktrees/\n")
        outer = self.f.worktree
        inner = self.inner(outer / ".claude/worktrees/in\rner", locked=True)
        self.f.review("approved")
        for command in ("merge", "cleanup"):
            with self.subTest(command=command):
                self.assert_holds(
                    self.last_step(self.finish(command, 3),
                                   "implementation worktree"),
                    outer, inner)
                self.assert_kept(outer, inner)
                self.assertTrue(self.f.git("branch", "--list", "issue-1"))
        self.take_away(inner)
        self.finish("cleanup", 0)
        self.assertFalse(outer.exists())
        self.assertFalse(self.f.git("branch", "--list", "issue-1"))

    def test_a_clean_worktree_counts_and_each_one_is_named(self) -> None:
        outer = Path(self.review_worktree("create")["path"])
        first = self.inner(outer / "a folder/inner")
        self.assert_holds(
            self.review_worktree("remove", expected=3)["error"],
            outer, first)
        # An error line shows a line break as a space.
        second = self.inner(outer / "a\nfolder/inner")
        message = self.review_worktree("remove", expected=3)["error"]
        for path in (outer, first, second):
            self.assertIn(shown(str(path)), message)

    def test_a_worktree_below_an_unreadable_folder_counts(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root reads every folder")
        outer = Path(self.review_worktree("create")["path"])
        inner = self.inner(outer / "closed/inner")
        (outer / "closed").chmod(0)
        self.addCleanup((outer / "closed").chmod, 0o700)
        self.assert_holds(
            self.review_worktree("remove", expected=3)["error"],
            outer, inner)

    def test_a_worktree_under_another_spelling_counts(self) -> None:
        outer = Path(self.review_worktree("create")["path"])
        spelled = outer.with_name(outer.name.upper())
        if not spelled.exists():
            self.skipTest("this file system tells letter cases apart")
        inner = self.inner(spelled / "inner")
        self.assertTrue(self.listed(inner))
        self.assert_holds(
            self.review_worktree("remove", expected=3)["error"],
            outer, inner)

    def test_only_an_absent_folder_counts_as_gone(self) -> None:
        # What takes the place of the folder above each worktree makes the
        # system report another error than an absent path. Each link would
        # hide that error when it were resolved first.
        outer = Path(self.review_worktree("create")["path"])
        (self.f.root / "a-file").write_text("a file", encoding="utf-8")
        # A chain of links that is too long for the system and for Python.
        chain = self.f.root / "chain"
        chain.mkdir()
        for number in range(1100):
            (chain / f"{number}").symlink_to(f"{number + 1}")
        for inner in (self.inner(outer / "folder/inner"),
                      self.inner(self.f.root / "elsewhere/inner")):
            shutil.rmtree(inner.parent)
            for target in (self.f.root / "a-file",
                           self.f.root / "a-file/../missing",
                           Path(inner.parent.name), chain / "0"):
                with self.subTest(inner=inner, target=target):
                    inner.parent.symlink_to(target)
                    self.assert_holds(
                        self.review_worktree("remove", expected=3)["error"],
                        outer, inner)
                    inner.parent.unlink()
        self.review_worktree("remove")

    def test_a_worktree_behind_a_link_counts(self) -> None:
        # Registered inside and moved out, and the other way round.
        outer = Path(self.review_worktree("create")["path"])
        for place, moved in ((outer / "folder", self.f.root / "moved"),
                             (self.f.root / "folder", outer / "moved")):
            with self.subTest(place=place):
                inner = self.inner(place / "inner", locked=True)
                place.rename(moved)
                place.symlink_to(moved)
                self.assert_holds(
                    self.review_worktree("remove", expected=3)["error"],
                    outer, inner)
                self.assert_kept(outer, inner)
                self.take_away(inner)
                place.unlink()

    def test_what_does_not_count(self) -> None:
        outer = Path(self.review_worktree("create")["path"])
        gone = self.inner(outer / "gone", locked=True)
        shutil.rmtree(gone)
        beside = self.inner(outer.with_name(outer.name + "-beside"))
        dangling = self.inner(self.f.root / "dangling")
        shutil.rmtree(dangling)
        dangling.symlink_to("missing")
        self.assertTrue(self.listed(gone))
        self.assertTrue(self.listed(dangling))
        self.review_worktree("remove")
        self.assertFalse(outer.exists())
        self.assertTrue((beside / "example.py").exists())


if __name__ == "__main__":
    unittest.main()
