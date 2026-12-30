"""How ``derive`` uses the base updates that Git reports (#250)."""

from dataclasses import replace
from pathlib import Path
import subprocess
import unittest

from tests._support import add_src_to_path
from tests.unit.test_conventions import (
    A, H, J, config, decision, evidence, review, snapshot,
)

add_src_to_path()

from magi_squad.commands import updated_from  # noqa: E402
from magi_squad.conventions import (  # noqa: E402
    derive, render_line, review_blockers,
)
from magi_squad.forge import Snapshot  # noqa: E402
from magi_squad.initialization import (  # noqa: E402
    MagiSquadError, Worktree,
)

UPDATES = [{"head": "1" * 40, "base": "2" * 40}, {"head": J, "base": A}]
REASON = f"{J} is no base update: a reason"


class BaseUpdateTests(unittest.TestCase):
    def state(
        self, s: Snapshot, found: tuple[list[dict], str | None], *,
        base: str = A, tip: str = A, local_head: str = J,
    ) -> dict:
        self.asked: list[str] = []

        def updates(reviewed: str) -> tuple[list[dict], str | None]:
            self.asked.append(reviewed)
            return found

        return derive(
            s, config(),
            (Worktree(Path("/repo/issue"), local_head, "refs/heads/issue-1"),),
            base, lambda a, b: a == b or a == A or (a == H and b == J),
            base_tip=tip, updates=updates)

    def test_the_approval_names_its_commit_and_the_updates(self) -> None:
        for updates in (UPDATES[1:], UPDATES):
            with self.subTest(count=len(updates)):
                state = self.state(
                    snapshot(reviews=(review(10),), head=J), (updates, None))
                self.assertEqual(self.asked, [H])
                self.assertEqual(state["approval"], {
                    "approved": True, "reasons": [], "reviewed_head": H,
                    "base_updates": updates, "not_carried": None})
                self.assertEqual(state["next_action"], "approved")
        # The review itself stays one of another head.
        self.assertFalse(state["reviews"][0]["current"])
        self.assertIsNone(state["current_review_unacted"])

    def test_a_head_that_is_none_says_why(self) -> None:
        state = self.state(
            snapshot(reviews=(review(10),), head=J), ([], REASON))
        self.assertEqual(state["approval"], {
            "approved": False,
            "reasons": ["latest review is not at the PR head"],
            "reviewed_head": None, "base_updates": [], "not_carried": REASON})
        self.assertEqual(state["next_action"], "launch_review")

    def test_git_is_asked_only_about_an_approval_of_another_head(self) -> None:
        for name, s, reviewed in (
            ("at the head", snapshot(reviews=(review(10, head=J),), head=J),
             J),
            ("no review", snapshot(head=J), None),
            ("no approval",
             snapshot(reviews=(review(10, "needs_human"),), head=J), None),
            ("an approval before the latest review",
             snapshot(reviews=(review(10), review(12, "needs_human")),
                      head=J), None),
        ):
            with self.subTest(name):
                state = self.state(s, (UPDATES, None))
                self.assertEqual(self.asked, [])
                self.assertEqual(
                    (state["approval"]["reviewed_head"],
                     state["approval"]["base_updates"],
                     state["approval"]["not_carried"]), (reviewed, [], None))

    def test_every_other_condition_still_ends_the_approval(self) -> None:
        s = snapshot(reviews=(review(10),), head=J)
        stop = evidence(11, render_line("stop", head=J, reason="design"))
        for name, changed, options in (
            ("stop", replace(s, conversation=(stop,)), {}),
            ("amendment", replace(s, conversation=(
                decision(11, body="## Task\n\nChanged."),)), {}),
            ("dismissal", replace(s, reviews=(
                replace(review(10), dismissed=True),)), {}),
            ("worktree", s, {"local_head": H}),
        ):
            with self.subTest(name):
                approval = self.state(
                    changed, (UPDATES, None), **options)["approval"]
                self.assertEqual(len(approval["reasons"]), 1)
                self.assertEqual(
                    (approval["approved"], approval["reviewed_head"],
                     approval["base_updates"], approval["not_carried"]),
                    (False, None, [], None))

    def test_the_moved_base_at_the_reviewed_head_and_at_another(self) -> None:
        for name, head, base, tip, moved in (
            ("reviewed, not moved", H, A, A, False),
            ("reviewed, moved", H, A, J, True),
            # The review's base decides there, not the merge-base.
            ("reviewed, moved to a commit it holds", H, H, H, True),
            ("update with the tip", J, H, H, False),
            ("update without the tip", J, A, H, True),
        ):
            with self.subTest(name):
                state = self.state(
                    snapshot(reviews=(review(10),), head=head),
                    (UPDATES, None), base=base, tip=tip, local_head=head)
                self.assertEqual(
                    [entry["kind"] for entry in review_blockers(state)],
                    ["base_moved"] * moved)

    def test_the_record_of_the_parents_must_be_complete(self) -> None:
        def git(*arguments: str) -> subprocess.CompletedProcess[str]:
            answers = {"rev-list": record, "merge-tree": A, "rev-parse": A}
            return subprocess.CompletedProcess(
                arguments, 0, answers.get(arguments[0], ""), "")

        record = f"{J} {H} {A}\n"
        self.assertEqual(updated_from(git, J, H, A), (H, A))
        for record in (f"{J} {H} {A[:12]}", f"{H} {H} {A}",
                       f"{J} {H} {'a' * 64}", ""):
            with self.subTest(record=record), self.assertRaisesRegex(
                    MagiSquadError, "no full record of its parents"):
                updated_from(git, J, H, A)


if __name__ == "__main__":
    unittest.main()
