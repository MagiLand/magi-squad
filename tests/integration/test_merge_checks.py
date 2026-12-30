"""``pr merge`` waits for the checks, on both fake forges (#272)."""

import json
import unittest

from tests.forge_support import (
    ForgeFixture, ForgejoFixture, finding, is_write,
)
from tests.integration.test_ci_checks import (
    check_run, forgejo_status, workflow_run,
)

EXCEPTION = "--accept-ci-exception"
QUOTE = "> Developer: merge it without that check."
# A name that JSON escapes, that ASCII lacks, and that str.splitlines breaks.
ODD_NAME = 'unit "é"\u2028x'
CONCLUSIONS = {
    "passed": "success", "failed": "failure", "skipped": "skipped",
}


# A field that the kind does not have, beside the ones that it has.
FOREIGN_FIELDS = (
    ("ci_check", {"name": "unit", "result": "failed"}, "id", 4242),
    ("ci_run", {"id": 4242}, "name", "unit"),
    ("ci_run", {"id": 4242}, "result", "failed"),
    ("ci_unavailable", {}, "name", "unit"),
    ("ci_none", {}, "result", None),
    ("ci_none", {}, "id", 4242),
    ("required_check", {"name": "unit", "result": None}, "id", 4242),
)


class MergeChecksContract:
    """One open PR; ``pr_checks`` is absent, so checks are expected."""

    fixture: type = ForgeFixture

    def setUp(self) -> None:
        self.f = f = self.fixture()
        self.addCleanup(f.close)
        f.initialize()
        f.configure_checks(None)
        self.head = f.candidate()
        f.create_pr()

    # Forge-specific: the rows of a head's checks.
    def row(self, name: str, result: str) -> dict:
        raise NotImplementedError

    def store(self, rows: list[dict]) -> object:
        raise NotImplementedError

    def seed(self, *checks: tuple[str, str], sha: str | None = None) -> None:
        model = self.f.read_model()
        model.setdefault("checks", {})[sha or self.head] = self.store(
            [self.row(name, result) for name, result in checks])
        self.f.save_model(model)

    def approve(self, *options: str, **more: object) -> None:
        self.f.review("approved", options=options, **more)
        self.f.decision(merge_instruction="record", body="")

    def writes(self) -> int:
        return len([c for c in self.f.read_model()["calls"] if is_write(c)])

    def merge(self, *options: str, expected: int = 0) -> dict:
        return self.f.cli("pr", "merge", "--as", "implementer", "--pr", "1",
                          *options, expected=expected, cwd=self.f.repo)

    def refused(self, *options: str) -> str:
        before = self.writes()
        error = self.merge(*options, expected=4)["error"]
        self.assertEqual(self.writes(), before)
        return error

    def entries(self) -> list[dict]:
        return self.f.status()["merge_blockers"]

    def same_answer(self, *expected: dict) -> str:
        """``status`` lists ``expected``, and ``pr merge`` without an option
        names each of these entries."""
        entries = self.entries()
        self.assertEqual(
            [{key: value for key, value in entry.items() if key != "message"}
             for entry in entries], list(expected))
        error = self.refused()
        for entry in entries:
            self.assertIn(entry["message"], error)
        plain = self.f.run(
            ["python3", "-m", "magi_squad", "status", "--pr", "1"],
            cwd=self.f.worktree).stdout.splitlines()
        self.assertEqual(
            [line for line in plain if line.startswith("Merge blocker: ")],
            ["Merge blocker: " + entry["message"]
             + (f' [{entry["flag"]}]' if entry["flag"] else "")
             for entry in entries])
        return error

    def allow(
        self, entries: object, *, head: str | None = None, expected: int = 0,
    ) -> dict:
        f = self.f
        return f.cli(
            "decision", "post", "--as", "implementer", "--pr", "1",
            "--finding", "none", "--kind", "ci-exception",
            "--recommendation", "followed", "--head", head or self.head,
            "--ci-exception", f.write("exception.json", json.dumps(entries)),
            "--body", f.write("decision.md", QUOTE), expected=expected)

    def check(self, name: str, result: str, flag: str | None = None) -> dict:
        return {"kind": "ci_check", "name": name, "result": result,
                "flag": flag}

    def required(
        self, name: str, result: str | None, flag: str | None = None,
    ) -> dict:
        return {"kind": "required_check", "name": name, "result": result,
                "flag": flag}

    # Each result.

    def test_only_passed_checks_let_an_approved_head_merge(self) -> None:
        self.approve()
        for result in ("pending", "failed"):
            with self.subTest(result=result):
                self.seed(("lint", "passed"), ("unit", result))
                self.assertEqual(self.f.status()["next_action"], "merge")
                error = self.same_answer(self.check("unit", result))
                self.assertIn('"unit"', error)
                self.assertIn(result, error)
        self.f.settings(checks_denied=["developer"])
        error = self.same_answer({"kind": "ci_unavailable", "flag": None})
        self.assertIn("403", error)
        self.f.settings(checks_denied=[])
        self.seed()
        error = self.same_answer({"kind": "ci_none", "flag": None})
        self.assertIn('"pr_checks": "none"', error)
        self.assertIn("Developer decides", error)
        self.assertEqual(self.f.status()["next_action"], "merge")
        # A skipped check that no review requires does not count, and
        # options that nothing needs change nothing.
        self.seed(("unit", "passed"), ("docs", "skipped"))
        self.assertEqual(self.entries(), [])
        self.assertTrue(self.merge(
            EXCEPTION, "--accept-local-ci", "--accept-merge-hold",
            "--accept-moved-base")["merged"])

    def test_with_pr_checks_none_an_existing_check_must_still_pass(
        self,
    ) -> None:
        self.f.configure_checks("none")
        self.approve()
        self.seed(("unit", "failed"))
        self.same_answer(self.check("unit", "failed"))
        self.seed()
        self.assertEqual(self.entries(), [])
        self.assertTrue(self.merge()["merged"])

    def test_a_name_reaches_the_terminal_without_control_characters(
        self,
    ) -> None:
        self.approve()
        self.seed(("unit\x1b[2J\nMerge blocker: none", "failed"))
        error = self.refused()
        self.assertIn("unit\\x1b[2J\\x0aMerge blocker: none", error)
        self.assertNotIn("\x1b", error)

    # Required checks.

    def test_a_required_check_must_have_passed(self) -> None:
        self.approve("--required-check", "unit")
        self.seed(("lint", "passed"), ("unit", "skipped"))
        self.assertEqual(self.f.status()["ci"]["summary"], "passed")
        self.same_answer(self.required("unit", "skipped"))
        self.seed(("lint", "passed"))
        self.same_answer(self.required("unit", None))
        # A failed one is one entry, and nothing is missed that is unread.
        self.seed(("unit", "failed"))
        self.same_answer(self.check("unit", "failed"))
        self.f.settings(checks_denied=["developer"])
        self.same_answer({"kind": "ci_unavailable", "flag": None})
        self.f.settings(checks_denied=[])
        self.seed(("lint", "passed"), ("unit", "passed"))
        self.assertTrue(self.merge()["merged"])

    def test_a_name_with_line_separators_stays_on_one_line(self) -> None:
        name = ODD_NAME + "\u2029y"
        self.approve("--required-check", name)
        self.seed(("lint", "passed"))
        self.same_answer(self.required(name, None))
        self.assertIn('unit "é"\\u2028x\\u2029y', self.entries()[0]["message"])

    def test_only_the_latest_review_requires_a_check(self) -> None:
        self.approve("--required-check", "unit")
        self.seed(("lint", "passed"))
        self.same_answer(self.required("unit", None))
        self.f.review("approved")
        self.assertEqual(self.entries(), [])

    # The other entries.

    def test_holds_and_a_moved_base_stand_beside_the_checks(self) -> None:
        f = self.f
        text = "Item 3: rules.\nItem 5: a\u2028format\u2029change."
        f.review("approved", sections={"merge-hold": text})
        self.assertEqual(f.status()["merge_hold"]["text"], text)
        self.seed(("unit", "failed"))
        hold = {"kind": "merge_hold", "flag": None}
        failed = self.check("unit", "failed")
        self.same_answer(hold, failed)
        # The release makes the option work; without it, the other message.
        self.assertIn("Item 3: rules. Item 5: a format change.; "
                      "--accept-merge-hold requires a hold-release",
                      self.refused("--accept-merge-hold"))
        f.decision(kind="hold-release")
        hold["flag"] = "--accept-merge-hold"
        self.same_answer(hold, failed)
        self.assertNotIn("merge hold", self.refused("--accept-merge-hold"))
        (f.repo / "other.py").write_text("other = 1\n")
        f.git("add", "other.py")
        f.git("commit", "-m", "test: move the base")
        f.git("push", "origin", "main")
        moved = {"kind": "base_moved", "flag": None}
        self.same_answer(hold, moved, failed)
        self.seed(("unit", "passed"))
        self.same_answer(hold, moved)
        # Alone, the moved base keeps the message that it always had.
        self.assertTrue(
            self.refused("--accept-merge-hold").startswith(
                "error: base branch moved since the approving review;"))
        self.assertTrue(self.merge(
            "--accept-merge-hold", "--accept-moved-base")["merged"])

    def test_a_head_without_approval_names_every_reason(self) -> None:
        self.f.review("changes_requested", [finding()])
        self.seed(("unit", "pending"))
        entries = self.entries()
        self.assertEqual({entry["kind"] for entry in entries},
                         {"not_approved", "unaddressed_findings", "ci_check"})
        error = self.refused()
        for entry in entries:
            self.assertIn(entry["message"], error)
        plain = self.f.run(
            ["python3", "-m", "magi_squad", "status", "--pr", "1"],
            cwd=self.f.worktree).stdout
        self.assertNotIn("Merge blocker: ", plain)

    # The permission.

    def test_a_permission_covers_what_it_lists_at_this_head(self) -> None:
        f = self.f
        self.approve("--required-check", "unit")
        self.seed(("lint", "passed"), ("unit", "skipped"))
        entries = self.entries()
        self.allow(entries)
        wire = f.read_model()["prs"]["1"]["conversation"][-1]["body"]
        self.assertEqual(wire.split("\n")[2:], [
            "Decision record: kind=ci-exception recommendation=followed", "",
            "CI exception: " + json.dumps({
                "head": self.head, "blockers": [
                    {"kind": "required_check", "name": "unit",
                     "result": "skipped"}]}),
            "", QUOTE])
        shown = f.status()["ci_exception"]
        self.assertEqual((shown["head"], shown["author"]),
                         (self.head, "developer"))
        self.assertEqual(shown["blockers"], [
            {"kind": "required_check", "name": "unit", "result": "skipped"}])
        covered = self.required("unit", "skipped", EXCEPTION)
        self.assertIn(f"{EXCEPTION} was not given",
                      self.same_answer(covered))
        # Another check, or the named one, that fails later refuses.
        self.seed(("lint", "failed"), ("unit", "skipped"))
        self.assertIn('"lint"', self.refused(EXCEPTION))
        self.assertNotIn('"unit"', self.refused(EXCEPTION))
        self.seed(("lint", "passed"), ("unit", "failed"))
        self.assertIn('"unit"', self.refused(EXCEPTION))
        # Only the latest permission counts.
        self.seed(("lint", "failed"), ("unit", "skipped"))
        self.allow([self.check("lint", "failed")])
        self.assertIn('"unit"', self.refused(EXCEPTION))
        self.allow([self.check("lint", "failed"),
                    self.required("unit", "skipped")])
        self.assertEqual({entry["flag"] for entry in self.entries()},
                         {EXCEPTION})
        # A new head needs a new one.
        old, self.head = self.head, f.push("value = 7\n")
        self.approve("--required-check", "unit")
        self.seed(("lint", "passed"), ("unit", "skipped"))
        self.assertIsNone(f.status()["ci_exception"])
        self.assertIn('"unit"', self.refused(EXCEPTION))
        self.assertIn(self.head, self.allow(
            self.entries(), head=old, expected=4)["error"])
        self.allow(self.entries())
        self.assertTrue(self.merge(EXCEPTION)["merged"])

    def test_a_permission_for_a_pending_check_ends_with_its_failure(
        self,
    ) -> None:
        self.approve()
        self.seed(("unit", "pending"))
        self.allow(self.entries())
        self.same_answer(self.check("unit", "pending", EXCEPTION))
        self.seed(("unit", "failed"))
        self.same_answer(self.check("unit", "failed"))
        self.assertIn("failed", self.refused(EXCEPTION))

    def test_unread_and_absent_checks_can_be_allowed(self) -> None:
        self.approve()
        self.f.settings(checks_denied=["developer"])
        self.allow(self.entries())
        self.same_answer({"kind": "ci_unavailable", "flag": EXCEPTION})
        # A permission for one state does not cover another.
        self.f.settings(checks_denied=[])
        self.assertIn("no check was found", self.refused(EXCEPTION))
        self.allow(self.entries())
        self.same_answer({"kind": "ci_none", "flag": EXCEPTION})
        self.assertTrue(self.merge(EXCEPTION)["merged"])

    def test_the_unread_checks_merge_with_a_permission(self) -> None:
        self.approve()
        self.f.settings(checks_denied=["developer"])
        self.allow(self.entries())
        self.assertTrue(self.merge(EXCEPTION)["merged"])

    def test_a_permission_is_a_record_and_lifts_nothing(self) -> None:
        f = self.f
        keys = ("next_action", "reasons", "gates", "approval",
                "merge_instruction", "general_decisions", "budget")

        def unchanged() -> None:
            before = f.status()
            self.allow(before["merge_blockers"][-1:])
            after = f.status()
            for key in keys:
                self.assertEqual(after[key], before[key], key)
            self.assertEqual(after["decisions"][-1]["kind"], "ci-exception")

        self.seed(("unit", "failed"))
        self.approve()
        with self.subTest("a standing instruction"):
            unchanged()
        f.review("needs_human")
        with self.subTest("an open question"):
            self.assertTrue(f.status()["gates"]["needs_decision"])
            unchanged()
        f.cli("stop", "post", "--as", "implementer", "--pr", "1",
              "--head", self.head, "--reason", "judgement",
              "--body", f.write("stop.md", "Scripted stop."))
        with self.subTest("a stop"):
            self.assertTrue(f.status()["gates"]["stopped"])
            unchanged()

    def test_decision_post_refuses_before_it_writes(self) -> None:
        f = self.f
        self.approve()
        self.seed(("unit", "failed"), ("lint", "passed"))
        entry = self.check("unit", "failed")
        base = ("decision", "post", "--as", "implementer", "--pr", "1",
                "--finding", "none", "--recommendation", "followed",
                "--body", f.write("decision.md", QUOTE))
        file = f.write("exception.json", json.dumps([entry]))
        both = ("--head", self.head, "--ci-exception", file)
        deep = f.write("deep.json", "[" * 25000 + "]" * 25000)
        before = self.writes()
        for name, options in (
            ("another kind", ("--kind", "answer", *both)),
            ("no options", ("--kind", "ci-exception")),
            ("no file", ("--kind", "ci-exception", *both[:2])),
            ("no head", ("--kind", "ci-exception", *both[2:])),
            ("a budget", ("--kind", "ci-exception", *both, "--budget", "9")),
            ("an empty path", ("--kind", "ci-exception", *both[:3], "")),
            ("an empty path with another kind",
             ("--kind", "answer", "--ci-exception", "")),
            ("an empty head with another kind",
             ("--kind", "answer", "--head", "")),
            ("a deep file", ("--kind", "ci-exception", *both[:3], deep)),
        ):
            with self.subTest(name):
                error = f.cli(*base, *options, expected=1)["error"]
                self.assertEqual(len(error.strip().splitlines()), 1)
        for name, entries, code in (
            ("empty", [], 1), ("no list", entry, 1), ("no entry", ["x"], 1),
            ("a hold", [{"kind": "merge_hold", "flag": None}], 1),
            ("a list as kind", [{"kind": ["ci_check"]}], 1),
            ("no result", [{"kind": "ci_check", "name": "unit"}], 1),
            ("a passed check", [self.check("lint", "passed")], 1),
            *((f"{kind} with {field}",
               [{"kind": kind, **more, field: value}], 1)
              for kind, more, field, value in FOREIGN_FIELDS),
            ("another result", [self.check("unit", "pending")], 4),
            ("another check", [self.check("lint", "failed")], 4),
            ("one too many", [entry, entry], 4),
            ("no checks", [{"kind": "ci_none"}], 4),
        ):
            with self.subTest(name):
                self.allow(entries, expected=code)
        self.allow([entry], head="a" * 40, expected=4)
        self.allow([entry], head=self.head[:7], expected=4)
        self.assertEqual(self.writes(), before)

    def test_a_record_line_without_its_entries_is_unknown(self) -> None:
        for text in ("", "CI exception: []", "CI exception: {",
                     'CI exception: {"head": "x", "blockers": []}',
                     *("CI exception: " + json.dumps({
                         "head": self.head,
                         "blockers": [{"kind": kind, **more, field: value}]})
                       for kind, more, field, value in FOREIGN_FIELDS)):
            with self.subTest(text=text):
                model = self.f.read_model()
                rows = model["prs"]["1"].setdefault("conversation", [])
                rows.append({
                    "id": 9000 + len(rows), "user": {"login": "developer"},
                    "created_at": f"2027-01-20T10:00:{len(rows):02}Z",
                    "body": "AGENT_SQUAD/0.5.0 DECISION finding=none\n\n"
                            "Decision record: kind=ci-exception"
                            f" recommendation=none\n\n{text}\n\n{QUOTE}"})
                self.f.save_model(model)
                state = self.f.status()
                self.assertEqual(state["decisions"][-1]["kind"], "unknown")
                self.assertIsNone(state["ci_exception"])
                self.assertIn(
                    ("malformed_decision_record", rows[-1]["id"]),
                    [(d["kind"], d["id"]) for d in state["diagnostics"]])

    # review post.

    def evidence(self) -> list[str]:
        body = self.f.status()["reviews"][-1]["body"]
        text = body.partition("## Evidence\n")[2]
        return text.partition("## Unanchored")[0].strip().split("\n")

    def test_the_options_write_the_first_lines_of_evidence(self) -> None:
        self.f.review(
            "approved", sections={"evidence": "Ran the tests.\n"},
            options=("--required-check", ODD_NAME, "--required-check", "b",
                     "--required-check", ODD_NAME,
                     "--local-ci", "accepted, it covers the change"))
        names = json.dumps([ODD_NAME, "b"])
        self.assertTrue(names.isascii())
        self.assertEqual(self.evidence(), [
            f"Required before merge: {names}", "",
            "Local CI: accepted, it covers the change", "",
            "Ran the tests."])
        self.seed(("lint", "passed"))
        self.assertEqual([entry["name"] for entry in self.entries()],
                         [ODD_NAME, "b"])
        self.f.review("approved",
                      options=("--local-ci", "not accepted, services"))
        self.assertEqual(self.evidence(),
                         ["Local CI: not accepted, services"])

    def test_review_post_refuses_the_lines_and_bad_options(self) -> None:
        for name, sections, options in (
            ("required", "Required before merge: none", ()),
            ("local", "Ran.\n\nLocal CI: accepted, x", ()),
            ("item", "- Local CI: accepted, x", ()),
            ("emphasis", "  * **`Required before merge:`** none", ()),
            ("empty name", "Ran.", ("--required-check", " ")),
            ("no answer", "Ran.", ("--local-ci", "yes")),
            ("two lines", "Ran.", ("--local-ci", "accepted, a\nb")),
            ("a line before", "Ran.", ("--local-ci", "\naccepted, x")),
            ("a space before", "Ran.", ("--local-ci", " accepted, x")),
            ("a line after", "Ran.", ("--local-ci", "accepted, x\n")),
            ("no reason", "Ran.", ("--local-ci", "accepted,  ")),
            ("another space", "-\u00a0Local CI: accepted, x", ()),
            ("a mixture", "\u2003* \u00a0_`Required before merge: []", ()),
        ):
            with self.subTest(name):
                before = len(self.f.read_model()["calls"])
                self.f.review("approved", sections={"evidence": sections},
                              options=options, expected=1)
                self.assertEqual(len(self.f.read_model()["calls"]), before)
        # A mention inside a line is no such line.
        self.f.review("approved", sections={
            "evidence": "The report has no Local CI: line."})

    def test_free_text_of_an_earlier_version_requires_nothing(self) -> None:
        self.approve(sections={"evidence": "PLACEHOLDER"})
        self.seed(("unit", "passed"))
        # What a local pass does with such a review: test_local_ci.py.
        for text in (
            "Required before merge: `unit`, by criterion 2",
            "Required before merge: none",
            'Ran.\n\nRequired before merge: ["other"]',
            'Required before merge: ["unit"]',
        ):
            with self.subTest(text=text):
                self.rewrite(text)
                self.assertEqual(self.entries(), [])

    def rewrite(self, evidence: str) -> None:
        """Replace the latest review's Evidence, as an earlier version or a
        person wrote it."""
        model = self.f.read_model()
        review = model["prs"]["1"]["reviews"][-1]
        head, _, _ = review["body"].partition("## Evidence\n")
        review["body"] = f"{head}## Evidence\n\n{evidence}"
        self.f.save_model(model)

    def test_resume_takes_the_evidence_of_an_earlier_version(self) -> None:
        old = "Required before merge: none"
        review = self.f.review("approved", sections={"evidence": "Ran."})
        before = self.f.status()["reviews"][-1]["body"]
        self.f.review("approved", sections={"evidence": old},
                      options=("--required-check", "unit"),
                      resume=review["review_id"])
        state = self.f.status()
        self.assertEqual(len(state["reviews"]), 1)
        self.assertEqual(state["reviews"][-1]["body"], before)


class GitHubMergeChecksTests(MergeChecksContract, unittest.TestCase):
    def row(self, name: str, result: str) -> dict:
        if result == "pending":
            return check_run(name, None, status="queued")
        return check_run(name, CONCLUSIONS[result])

    def store(self, rows: list[dict]) -> object:
        return {"check_runs": rows}

    def test_an_unfinished_run_refuses_until_it_is_allowed(self) -> None:
        self.approve()
        model = self.f.read_model()
        model["checks"] = {self.head: {
            "check_runs": [check_run("unit")],
            "workflow_runs": [workflow_run(4242, "in_progress")]}}
        self.f.save_model(model)
        run = {"kind": "ci_run", "id": 4242, "flag": None}
        self.assertIn("4242", self.same_answer(run))
        self.allow([{"kind": "ci_run", "id": 4243}], expected=4)
        self.allow([{"kind": "ci_run", "id": True}], expected=1)
        self.allow(self.entries())
        self.same_answer({**run, "flag": EXCEPTION})
        self.assertTrue(self.merge(EXCEPTION)["merged"])

    def test_two_checks_of_one_name_need_two_permissions(self) -> None:
        self.approve()
        self.seed(("unit", "failed"))
        model = self.f.read_model()
        model["checks"][self.head] = {
            "check_runs": [check_run("unit", "failure", suite=1),
                           check_run("unit", "failure", suite=2)],
            "workflow_runs": [
                {"check_suite_id": 1, "event": "pull_request"},
                {"check_suite_id": 2, "event": "push"}]}
        self.f.save_model(model)
        entries = self.entries()
        self.assertEqual(len(entries), 2)
        self.allow(entries[:1])
        self.assertEqual([entry["flag"] for entry in self.entries()],
                         [EXCEPTION, None])
        self.refused(EXCEPTION)
        self.allow(entries)
        self.assertTrue(self.merge(EXCEPTION)["merged"])


class ForgejoMergeChecksTests(MergeChecksContract, unittest.TestCase):
    fixture = ForgejoFixture

    def row(self, name: str, result: str) -> dict:
        return forgejo_status(name, CONCLUSIONS.get(result, result))

    def store(self, rows: list[dict]) -> object:
        return rows


if __name__ == "__main__":
    unittest.main()
