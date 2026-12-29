"""#263: a worktree is kept while another one lies inside it, and a review
checkout while it may be in use in another running Herdr session.

Every test runs through the CLI against real Git, the fake GitHub, and the
fake Herdr, whose sessions give workspace IDs of their own.
"""

import json
import os
from pathlib import Path
import shutil
import sys
import unittest

from magi_squad.reviewer import OWNER_FILE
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
        return f"worktree {path}\n" in self.f.git(
            "worktree", "list", "--porcelain")

    def records(self) -> dict[str, str]:
        """The ownership record of each review checkout."""
        admin = self.f.repo / ".git/worktrees"
        return {p.parent.name: p.read_text(encoding="utf-8")
                for p in admin.glob(f"*/{OWNER_FILE}")}

    def assert_holds(self, message: str, outer: Path, *inner: Path) -> None:
        self.assertIn(
            f"{outer} holds another worktree and is not removed: "
            + ", ".join(map(str, inner)), message)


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
        inner = self.inner(outer / ".claude/worktrees/inner", locked=True)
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
        first = self.inner(outer / "first")
        self.assert_holds(
            self.review_worktree("remove", expected=3)["error"],
            outer, first)
        second = self.inner(outer / "folder/second")
        self.assert_holds(
            self.review_worktree("remove", expected=3)["error"],
            outer, first, second)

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
        # A file takes the place of the folder above each worktree, so the
        # system reports another error than an absent path.
        outer = Path(self.review_worktree("create")["path"])
        for inner in (self.inner(outer / "folder/inner"),
                      self.inner(self.f.root / "elsewhere/inner")):
            with self.subTest(inner=inner):
                shutil.rmtree(inner.parent)
                inner.parent.write_text("a file", encoding="utf-8")
                self.assert_holds(
                    self.review_worktree("remove", expected=3)["error"],
                    outer, inner)
                inner.parent.unlink()
        self.review_worktree("remove")

    def test_what_does_not_count(self) -> None:
        outer = Path(self.review_worktree("create")["path"])
        gone = self.inner(outer / "gone", locked=True)
        shutil.rmtree(gone)
        beside = self.inner(outer.with_name(outer.name + "-beside"))
        self.assertTrue(self.listed(gone))
        self.review_worktree("remove")
        self.assertFalse(outer.exists())
        self.assertTrue((beside / "example.py").exists())


class OtherSessionTests(CheckoutTestCase):
    """The Reviewer starts in the session ``fixture``; the Implementer then
    runs in the session ``second``."""

    def setUp(self) -> None:
        super().setUp()
        self.reviewer = self.launch()
        self.checkout = Path(self.reviewer["worktree"])
        self.f.herdr_settings(implementer=False)
        self.f.herdr_session(
            "second", implementer={"cwd": str(self.f.repo)})
        self.unsaved = self.checkout / "unsaved.txt"
        # The fake fills in the second session at its first call.
        self.assertEqual(self.f.status()["next_action"], "launch_review")
        self.remember()

    def remember(self) -> None:
        self.before = self.state()

    def state(self) -> dict:
        """The resources of both sessions, the changing calls that reached
        them, and the ownership records."""
        root = self.f.herdr_model()
        found = {"records": self.records()}
        for name, model in (("fixture", root),
                            ("second", root["sessions"]["second"])):
            found[name] = {
                key: model[key]
                for key in ("workspaces", "tabs", "panes", "agents")}
            found[name]["changes"] = [
                c for c in model["calls"]
                if c[:2] in CHANGES and "--help" not in c]
        return found

    def assert_unchanged(self) -> None:
        self.assertEqual(self.state(), self.before)
        self.assertTrue((self.checkout / "example.py").exists())
        self.assertTrue(self.listed(self.checkout))

    def edit(self, change) -> None:
        """Change the first session, then the second one, in the model."""
        root = self.f.herdr_model()
        change(root, root["sessions"]["second"])
        self.f.save_herdr(root)
        self.remember()

    def take_the_id(self, here: dict, other: dict) -> None:
        """``other`` uses the recorded ID for a workspace of its own."""
        other.update(
            workspaces=[{**here["workspaces"][0], "label": "another",
                         "worktree": None}],
            tabs=here["tabs"],
            panes=[{**here["panes"][0], "cwd": "/", "agent": None,
                    "terminal_id": "another-terminal"}],
            agents=[], next_id=2)

    def test_closing_keeps_the_checkout_and_names_the_session(self) -> None:
        self.unsaved.write_text("draft", encoding="utf-8")
        error = self.close(expected=3)["error"]
        self.assertIn(
            f"{self.checkout} may be in use in the Herdr session fixture: the"
            f" workspace {self.reviewer['workspace_id']} of"
            f" {self.reviewer['name']} is open there", error)
        self.assert_unchanged()
        self.f.review("approved")
        detail = self.last_step(self.finish("merge", 3), "review worktree")
        self.assertIn("may be in use in the Herdr session fixture", detail)
        self.assert_unchanged()
        self.assertEqual(self.unsaved.read_text(encoding="utf-8"), "draft")

    def test_a_launch_for_a_new_head_lists_the_reviewer_as_retained(
        self,
    ) -> None:
        self.f.push(SECOND)
        result = self.launch()
        self.assertEqual(result["closed"], [])
        self.assertEqual([e["name"] for e in result["retained"]],
                         [self.reviewer["name"]])
        self.assertIn("may be in use in the Herdr session fixture",
                      result["retained"][0]["reason"])
        after = self.state()
        self.assertEqual(after["fixture"], self.before["fixture"])
        for name, record in self.before["records"].items():
            self.assertEqual(after["records"][name], record)
        self.assertTrue((self.checkout / "example.py").exists())
        self.assertEqual([w["label"] for w in after["second"]["workspaces"]],
                         [result["name"]])

    def test_each_reason_keeps_the_checkout(self) -> None:
        original = self.f.herdr_model()

        def elsewhere(here: dict) -> None:
            here["workspaces"][0]["worktree"] = None
            here["panes"][0]["cwd"] = here["agents"][0]["cwd"] = "/"

        def only_a_pane(here: dict, _: dict) -> None:
            here["workspaces"][0].update(
                workspace_id="w9", label="mine", worktree=None)
            here["panes"][0].update(
                workspace_id="w9", cwd=str(self.checkout / "tests"))
            here["agents"] = []

        def only_the_workspace(here: dict, _: dict) -> None:
            elsewhere(here)

        def not_utf8(here: dict, _: dict) -> None:
            elsewhere(here)
            here["workspaces"][0]["label"] = "mine"
            here["settings"]["snapshot_not_utf8"] = True

        def unreadable(here: dict, _: dict) -> None:
            here["settings"]["unreachable"] = True

        def without(key: str):
            def change(here: dict, _: dict) -> None:
                elsewhere(here)
                here["workspaces"][0]["label"] = "mine"
                here[key] = "broken"
            return change

        def no_identity(value: object):
            def change(here: dict, _: dict) -> None:
                elsewhere(here)
                here["workspaces"][0]["workspace_id"] = value
            return change

        def unplaced(here: dict, _: dict) -> None:
            elsewhere(here)
            here["workspaces"][0]["label"] = "mine"
            here["panes"][0]["cwd"] = str(self.f.repo / "example.py")

        for reason, change, found in (
            ("only the workspace", only_the_workspace, "is open there"),
            ("only a pane", only_a_pane,
             "an unowned Herdr pane still uses this worktree"),
            ("cannot be read", unreadable, "fixture Herdr is unreachable"),
            ("not UTF-8", not_utf8,
             "the output of herdr api snapshot is not valid UTF-8"),
            ("no workspaces", without("workspaces"),
             "Herdr snapshot has no valid workspaces array"),
            ("no panes", without("panes"),
             "Herdr snapshot has no valid panes array"),
            ("no agents", without("agents"),
             "Herdr snapshot has no valid agents array"),
            ("a null identity", no_identity(None),
             "Herdr snapshot has an invalid workspace_id"),
            ("an empty identity", no_identity(""),
             "Herdr snapshot has an invalid workspace_id"),
            ("a directory that cannot be placed", unplaced,
             "cannot resolve Herdr pane directory"),
        ):
            with self.subTest(reason=reason):
                self.f.save_herdr(original)
                self.edit(change)
                error = self.close(expected=3)["error"]
                self.assertIn("may be in use in the Herdr session fixture: ",
                              error)
                self.assertIn(found, error)
                self.assert_unchanged()

    def test_the_checkout_goes_when_no_session_has_it(self) -> None:
        def stopped(here: dict, _: dict) -> None:
            # Its last inventory still names the Reviewer.
            here["settings"]["running"] = False

        def nothing_there(here: dict, _: dict) -> None:
            here.update(workspaces=[], tabs=[], panes=[], agents=[])

        def same_id(here: dict, _: dict) -> None:
            here["workspaces"][0].update(label="mine", worktree=None)
            here["panes"][0]["cwd"] = "/"
            here["agents"] = []

        original = self.f.herdr_model()
        for case, change in (("stopped", stopped),
                             ("nothing there", nothing_there),
                             ("the same ID", same_id)):
            with self.subTest(case=case):
                self.f.save_herdr(original)
                self.edit(change)
                result = self.close()
                self.assertEqual(result["workspace"], "already closed")
                self.assertEqual(result["removed"], str(self.checkout))
                self.assertFalse(self.checkout.exists())
                after = self.state()
                for name in ("fixture", "second"):
                    self.assertEqual(after[name], self.before[name])
                # The same checkout and record again for the next case.
                self.review_worktree("create")
                for name, record in self.before["records"].items():
                    (self.f.repo / ".git/worktrees" / name / OWNER_FILE
                     ).write_text(record, encoding="utf-8")

    def test_an_id_in_use_here_is_named_with_its_label(self) -> None:
        self.edit(self.take_the_id)
        ident = self.reviewer["workspace_id"]
        self.assertIn(
            "workspace identity or isolation cannot be verified: the Herdr"
            f" session second uses the ID {ident} for a workspace with the"
            " label 'another'", self.close(expected=3)["error"])
        self.assert_unchanged()

    def test_a_launch_for_the_same_head_is_refused(self) -> None:
        def nothing(here: dict, other: dict) -> None:
            pass

        def unreadable(_: dict, other: dict) -> None:
            other["settings"]["snapshot_failure"] = True

        refused = f"error: reviewer launch refused: {self.checkout} may be in"
        original = self.f.herdr_model()
        for case, change, unsaved, found in (
            ("the Reviewer elsewhere", nothing, False,
             " use in the Herdr session fixture: the workspace"),
            ("the ID in use here", self.take_the_id, False,
             " use in the Herdr session fixture: the workspace"),
            ("an unsaved file", nothing, True,
             " use in the Herdr session fixture: the workspace"),
            ("this session unread", unreadable, False,
             " use, because the inventory of the Herdr session second cannot"
             " be read: "),
        ):
            with self.subTest(case=case):
                self.f.save_herdr(original)
                self.edit(change)
                if unsaved:
                    self.unsaved.write_text("draft", encoding="utf-8")
                self.assertIn(refused + found,
                              self.launch(expected=1)["error"])
                self.assert_unchanged()
                self.assertEqual(self.unsaved.exists(), unsaved)
                self.unsaved.unlink(missing_ok=True)

    def test_a_refused_launch_closes_no_reviewer_of_another_head(
        self,
    ) -> None:
        # A checkout of another head that nothing uses.
        other = self.f.push(SECOND)
        self.f.cli("review-worktree", "create", "--pr", "1", "--head", other)
        self.f.git("reset", "-q", "--hard", self.head, cwd=self.f.worktree)
        self.f.git("push", "-q", "--force", "origin", "HEAD:issue-1",
                   cwd=self.f.worktree)
        self.f.git("fetch", "-q", "origin")
        self.remember()
        self.assertIn("may be in use in the Herdr session fixture",
                      self.launch(expected=1)["error"])
        self.assert_unchanged()

    def test_a_launch_goes_on_when_the_other_workspace_is_closed(
        self,
    ) -> None:
        def closed(here: dict, other: dict) -> None:
            # A pane of the Implementers' own session is in the checkout. A
            # launch goes on with that, as it did before.
            other.update(
                workspaces=[{**here["workspaces"][0], "worktree": None,
                             "workspace_id": "w9", "label": "mine"}],
                tabs=[{"workspace_id": "w9", "tab_id": "w9:t1"}],
                panes=[{**here["panes"][0], "workspace_id": "w9",
                        "pane_id": "w9:p1", "agent": None}])
            here.update(workspaces=[], tabs=[], panes=[], agents=[])

        self.edit(closed)
        result = self.launch()
        self.assertTrue(result["reused"])
        self.assertEqual(result["worktree"], str(self.checkout))
        after = self.state()
        self.assertEqual(after["fixture"], self.before["fixture"])
        self.assertEqual([a["name"] for a in after["second"]["agents"]],
                         [self.reviewer["name"]])

    def test_a_second_listing_that_fails_keeps_everything(self) -> None:
        for command, expected in ((self.close, 3), (self.launch, 1)):
            with self.subTest(expected=expected):
                self.f.herdr_settings(session_lists_left=1)
                self.assertIn(
                    f"{self.checkout} may be in use in another Herdr session,"
                    " because the sessions cannot be listed: ",
                    command(expected=expected)["error"])
                self.assertEqual(self.f.herdr_model()["settings"][
                    "session_lists_left"], 0)
                self.assert_unchanged()


class ReuseTests(CheckoutTestCase):
    """A launch that uses a checkout again asks no other session while the
    Implementers' session holds the workspace, or the record names none."""

    def test_the_other_sessions_are_not_asked(self) -> None:
        self.review_worktree("create")
        self.f.herdr_session("other", unreachable=True)
        first = self.launch()
        self.assertTrue(first["reused"])
        # The agent has exited; its workspace is still open here.
        model = self.f.herdr_model()
        model["agents"] = []
        model["panes"][0].update(agent=None, agent_status="unknown")
        self.f.save_herdr(model)
        second = self.launch()
        self.assertTrue(second["reused"])
        self.assertEqual(second["workspace_id"], first["workspace_id"])
        self.assertEqual(self.close()["removed"], first["worktree"])
        self.assertNotIn(
            ["api", "snapshot"],
            self.f.herdr_model()["sessions"]["other"]["calls"])


if __name__ == "__main__":
    unittest.main()
