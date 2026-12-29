"""#264: a finding's title reads back from a review as it was posted.

Every test runs through the CLI against a fake forge and real Git.
"""

import unittest

from tests.forge_support import ForgeFixture, ForgejoFixture, finding

HOLD = {"merge-hold": "Item 6: the Developer looks at it."}


def pair(first: str, last: str) -> list[dict]:
    """Two entries of a ``--threads`` file; the last title ends the text of
    the review's Findings list."""
    return [finding(title=first, line=1), finding(title=last, line=2)]


class FindingTitleTests(unittest.TestCase):
    def fixture(self, kind: type = ForgeFixture) -> ForgeFixture:
        f = kind()
        self.addCleanup(f.close)
        f.initialize()
        f.candidate()
        f.create_pr()
        return f

    def assert_threads(self, f: ForgeFixture, titles: list[str]) -> None:
        """Every finding has its title, its thread, and no diagnostic."""
        state = f.status()
        self.assertEqual(
            [(item["title"], item["unanchored"], item["root"] is None)
             for item in state["findings"]],
            [(title, False, False) for title in titles])
        self.assertEqual(state["diagnostics"], [])

    def test_a_title_is_published_without_the_whitespace_around_it(
        self,
    ) -> None:
        for kind in (ForgeFixture, ForgejoFixture):
            f = self.fixture(kind)
            titles = []
            for title in ("Last ", "Last\t", "Last\u00a0", "Last\n",
                          " Last"):
                with self.subTest(forge=kind.__name__, title=title):
                    f.review("changes_requested", pair("First", title))
                    titles += ["First", "Last"]
                    self.assert_threads(f, titles)

    def test_resume_posts_the_thread_of_a_trimmed_title(self) -> None:
        f = self.fixture(ForgejoFixture)
        f.settings(fail_roots=["REV-2"])
        threads = pair(" First", "Last ")
        f.review("changes_requested", threads, expected=1)
        state = f.status()
        self.assertEqual(state["next_action"], "open_threads")
        f.settings(fail_roots=[])
        f.review("changes_requested", threads,
                 resume=state["reviews"][0]["id"])
        self.assert_threads(f, ["First", "Last"])

    def test_a_trimmed_title_keeps_the_deferred_status(self) -> None:
        # The thread kept the whitespace that the Findings list lost, and
        # the finding was no longer deferred.
        for kind in (ForgeFixture, ForgejoFixture):
            with self.subTest(forge=kind.__name__):
                f = self.fixture(kind)
                f.review("changes_requested", [finding()])
                f.reply("REV-1", "Rejected.", disposition="rejected")
                f.reply("REV-1", "Checked.",
                        verification="rejection-accepted")
                f.cli("stop", "post", "--as", "reviewer", "--pr", "1",
                      "--head", f.git("rev-parse", "HEAD", cwd=f.worktree),
                      "--reason", "budget",
                      "--body", f.write("stop.md", "Scripted stop."))
                f.cli("decision", "post", "--as", "implementer", "--pr", "1",
                      "--finding", "none", "--kind", "closing-pass",
                      "--budget", "5", "--recommendation", "followed",
                      "--body", f.write("decision.md", "> A closing pass."))
                f.review("approved", [{
                    **finding("optional", "Deferred "), "deferred": True,
                }], sections=HOLD)
                deferred = f.status()["findings"][-1]
                self.assertEqual((deferred["title"], deferred["deferred"]),
                                 ("Deferred", True))
                refused = f.review("approved", expected=4)
                self.assertIn("deferred findings are not verified as fixed:"
                              " REV-2", refused["error"])

    def test_a_title_that_is_not_one_line_makes_no_forge_call(self) -> None:
        for kind in (ForgeFixture, ForgejoFixture):
            f = self.fixture(kind)
            before = f.read_model()
            for title, message in (
                (" \u00a0", "thread.title must not be empty"),
                ("One\nTwo", "thread.title must be one line"),
                # As a heading, the second line hid the merge hold.
                ("Note\u2028## Unanchored findings",
                 "thread.title must be one line"),
            ):
                with self.subTest(forge=kind.__name__, title=title):
                    refused = f.review(
                        "changes_requested", [finding(title=title)],
                        sections=HOLD, expected=1)
                    self.assertEqual(refused["error"], f"error: {message}")
            self.assertEqual(f.read_model(), before)


if __name__ == "__main__":
    unittest.main()
