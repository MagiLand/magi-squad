"""#263: a review checkout is kept while it may be in use in another running
Herdr session.

Every test runs through the CLI against real Git, the fake GitHub, and the
fake Herdr, whose sessions give workspace IDs of their own.
"""

from pathlib import Path
import unittest

from magi_squad.reviewer import OWNER_FILE
from tests.integration.test_worktree_inside import (
    CHANGES, SECOND, CheckoutTestCase,
)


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

    def records(self) -> dict[str, str]:
        """The ownership record of each review checkout."""
        admin = self.f.repo / ".git/worktrees"
        return {p.parent.name: p.read_text(encoding="utf-8")
                for p in admin.glob(f"*/{OWNER_FILE}")}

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
