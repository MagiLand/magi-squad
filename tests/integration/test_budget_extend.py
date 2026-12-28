"""The checkpoint and ``budget extend`` (#241).

Every check runs against both fake forges with real Git and the CLI.
"""

import json
from typing import Callable
import unittest

from tests.forge_support import (
    ForgeFixture, ForgejoFixture, TASK, finding, is_write,
)

WHY = "No common cause. The wider check covered example.py."
HINT = "budget extend comes first, because an automatic extension is available"
NO_HINT = "a DECISION with budget= is required"
USED = "the number of automatic extensions is used"


class ExtendContract:
    fixture = ForgeFixture

    def setUp(self) -> None:
        self.f = f = self.fixture()
        self.addCleanup(f.close)
        f.initialize()
        self.head = f.candidate()
        f.create_pr()

    # Helpers -------------------------------------------------------------

    def configure(self, **fields: int) -> None:
        path = self.f.repo / ".agent-squad/config.json"
        path.write_text(json.dumps(
            {**json.loads(path.read_text()), **fields}))

    def extend(self, body: str = WHY, expected: int = 0) -> dict:
        return self.f.cli(
            "budget", "extend", "--as", "implementer", "--pr", "1",
            "--body", self.f.write("extend.md", body), expected=expected)

    def launch(self, expected: int = 0) -> dict:
        return self.f.cli("reviewer", "launch", "--pr", "1",
                          expected=expected)

    def without_a_write(
        self, run: Callable[[], dict], *, no_call: bool = False,
    ) -> str:
        """The error of ``run``, which writes nothing to the forge."""
        before = self.f.read_model()
        error = run()["error"]
        after = self.f.read_model()
        calls = after["calls"][len(before["calls"]):]
        self.assertEqual([c for c in calls if is_write(c)], [])
        if no_call:
            self.assertEqual(calls, [])
        self.assertEqual(after["prs"], before["prs"])
        return error

    def refusal(self) -> list[str]:
        """The reasons with which ``budget extend`` exits 4 now."""
        error = self.without_a_write(lambda: self.extend(expected=4))
        start = "error: budget extend refused: "
        self.assertTrue(error.startswith(start), error)
        return error.removeprefix(start).split("; ")

    def ask_for_changes(self, line: int) -> None:
        """One review that asks for changes, answered so that the next
        review of the same head may start."""
        number = len(self.f.status()["reviews"]) + 1
        self.f.review("changes_requested", [finding(line=line)])
        self.f.reply(f"REV-{number}", "Scripted rejection.",
                     disposition="rejected")

    def stop(self, reason: str) -> None:
        self.f.cli("stop", "post", "--as", "reviewer", "--pr", "1",
                   "--head", self.head, "--reason", reason,
                   "--body", self.f.write("stop.md", "Scripted stop."))

    # The loop ------------------------------------------------------------

    def test_one_extension_and_then_the_developer(self) -> None:
        f = self.f
        f.decision(merge_instruction="record", body="> Start issue #1.")
        instruction = f.status()["merge_instruction"]
        self.assertIsNotNone(instruction)
        self.assertEqual(self.refusal(),
                         ["reviews remain in the budget (0 of 3 used)"])
        for line in (1, 2, 3):
            self.ask_for_changes(line)
        state = f.status()
        self.assertEqual(state["next_action"], "checkpoint")
        self.assertEqual(state["extensions"], [])
        self.assertEqual(state["budget"], {
            "effective": 3, "used": 3, "remaining": 0, "extension_step": 3,
            "automatic_extension_available": True})
        error = self.without_a_write(lambda: self.launch(expected=4))
        self.assertIn("budget_exhausted", error)
        self.assertIn(HINT, error)
        self.assertNotIn("DECISION", error)

        posted = self.extend("  \n" + WHY + "\n\nIt changed nothing.\n")
        self.assertEqual(posted["budget"], 6)
        body = ("AGENT_SQUAD/0.5.0 EXTENDED budget=6\n\n" + WHY
                + "\n\nIt changed nothing.")
        self.assertEqual(posted["comment"]["body"], body)
        self.assertEqual(posted["comment"]["author"], "developer")
        row = f.read_model()["prs"]["1"]["conversation"][-1]
        self.assertEqual((row["id"], row["body"]),
                         (posted["comment"]["id"], body))
        state = f.status()
        self.assertEqual(state["extensions"],
                         [{**posted["comment"], "budget": 6}])
        self.assertEqual(state["next_action"], "launch_review")
        self.assertEqual(state["budget"], {
            "effective": 6, "used": 3, "remaining": 3, "extension_step": 3,
            "automatic_extension_available": False})
        self.assertEqual(state["merge_instruction"], instruction)
        self.assertEqual(state["diagnostics"], [])
        # A second run finds reviews in the budget and no extension left.
        self.assertEqual(self.refusal(), [
            "reviews remain in the budget (3 of 6 used)",
            USED + " (1 of 1)"])

        # The loop goes on to a fourth review, and to a sixth.
        self.launch()
        f.cli("reviewer", "close", "--pr", "1")
        for line in (1, 2, 3):
            self.ask_for_changes(line)
        state = f.status()
        self.assertEqual(state["budget"]["used"], 6)
        self.assertEqual(state["next_action"], "needs_decision")
        self.assertEqual(self.refusal(), [USED + " (1 of 1)"])
        error = self.without_a_write(lambda: self.launch(expected=4))
        self.assertIn(NO_HINT, error)
        self.assertNotIn("budget extend", error)
        # The Developer's own budget continues it, as before.
        f.decision(budget=9)
        self.assertEqual(f.status()["budget"]["effective"], 9)

    def test_each_reason_for_a_refusal(self) -> None:
        f = self.f
        self.configure(max_review_passes=1)
        f.review("approved")
        self.assertEqual(self.refusal(), ["the head is approved"])
        # A Task amendment without a budget ends the approval.
        f.decision(task=TASK.replace("Exercise", "Amend"))
        self.assertEqual(f.status()["next_action"], "checkpoint")
        for reason in ("budget", "repeat"):
            self.stop(reason)
            self.assertEqual(self.refusal(), ["the pull request is stopped"])
            f.decision(kind="continuation")
            self.assertEqual(f.status()["next_action"], "checkpoint")
        self.configure(automatic_review_extensions=0)
        self.assertEqual(self.refusal(), [USED + " (0 of 0)"])
        self.assertEqual(f.status()["next_action"], "needs_decision")
        error = self.without_a_write(lambda: self.launch(expected=4))
        self.assertEqual(
            error, "error: reviewer launch refused: budget_exhausted; "
            + NO_HINT)
        self.configure(automatic_review_extensions=1)
        f.review("needs_human")
        question = "the pull request needs a Developer decision"
        self.assertEqual(self.refusal(), [question])
        f.decision(budget=3)
        f.review("needs_human")
        limit = ("a DECISION with budget= exists, and the Developer's budget"
                 " is a limit")
        self.assertEqual(self.refusal(), [question, limit])
        f.decision()
        self.assertEqual(self.refusal(), [limit])
        model = f.read_model()
        model["prs"]["1"]["state"] = "closed"
        f.save_model(model)
        self.assertEqual(self.refusal(),
                         ["the pull request is not open", limit])

    def test_a_body_is_checked_before_any_forge_call(self) -> None:
        for body, message in (
            ("", "budget extend body must not be empty"),
            (" \n\t\n", "budget extend body must not be empty"),
            ("AGENT_SQUAD/0.5.0 EXTENDED budget=9\n\nMine.",
             "the CLI writes the EXTENDED line"),
            ("\n[REV-1] is fixed.", "the CLI writes the EXTENDED line"),
            ("NOT FIXED was the answer.", "the CLI writes the EXTENDED line"),
        ):
            with self.subTest(body=body):
                self.assertIn(message, self.without_a_write(
                    lambda: self.extend(body, expected=1), no_call=True))

    def test_the_step_and_a_second_extension(self) -> None:
        f = self.f
        self.configure(review_extension_step=2,
                       automatic_review_extensions=2)
        for _ in range(2):
            f.review("needs_human")
            f.decision()
        # The setting now allows fewer reviews than the PR has used: the new
        # budget counts from the reviews used.
        self.configure(max_review_passes=1)
        self.assertEqual(f.status()["budget"]["remaining"], -1)
        self.assertEqual(self.extend()["budget"], 4)
        for line in (1, 2):
            f.review("changes_requested", [finding(line=line)])
        # The open findings do not hide the checkpoint.
        state = f.status()
        self.assertEqual(state["next_action"], "checkpoint")
        self.assertTrue(state["gates"]["unaddressed_findings"])
        self.assertEqual(self.extend()["budget"], 6)
        state = f.status()
        self.assertEqual(state["next_action"], "address_findings")
        self.assertEqual([e["budget"] for e in state["extensions"]], [4, 6])
        self.assertEqual(state["budget"], {
            "effective": 6, "used": 4, "remaining": 2, "extension_step": 2,
            "automatic_extension_available": False})


class GitHubExtendTests(ExtendContract, unittest.TestCase):
    pass


class ForgejoExtendTests(ExtendContract, unittest.TestCase):
    fixture = ForgejoFixture


if __name__ == "__main__":
    unittest.main()
