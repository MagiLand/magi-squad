"""The checks before a merge in the skills and the documents (#272)."""

import re
import unittest

from tests._support import PROJECT_ROOT, add_src_to_path, flat, section

add_src_to_path()

from magi_squad.conventions import CI_ENTRY_FIELDS  # noqa: E402
from magi_squad.skills import packaged_skill  # noqa: E402

# Each rule of part 6 of the Task, by skill and section, in order.
RULES = {
    ("squad-implementer", "7. Human decisions and Task amendments"): (
        "- `ci-exception`: the Developer allows the merge although CI entries "
        "of `merge_blockers`, or its `final_run` entry, block it (below).",
        "`task-approval`, `hold-release`, `ci-exception`, and `final-run` are "
        "records: like a standing instruction, none of them lifts a stop or "
        "settles `needs_decision`.",
        "Only the Developer's own words about these entries at this commit "
        "allow a `ci-exception`. A standing merge instruction, a wish to "
        "merge that names no entry, and a permission for an earlier head "
        "are not such words.",
        "`magi-squad decision post --as implementer --pr <PR> --finding none "
        "--kind ci-exception --recommendation <value> --head <full-sha> "
        "--ci-exception <file> --body <file>`, whose body file quotes the "
        "Developer.",
        "Only the latest one for the current head counts, so a second one "
        "repeats the entries that the first one allowed.",
        "Never add `pr_checks` to the configuration on your own judgement. "
        "Only the Developer decides that a repository runs no checks on pull "
        "requests.",
    ),
    ("squad-implementer", "8. Approval, review before merge, and finishing"): (
        "When `next_action` is `approved`, read `merge_blockers` in `status "
        "--json` before you report the approval, also when no review was an "
        "early start.",
        "A `flag` of `--accept-local-ci` counts only while the local pass "
        "counts under “Using a local CI run” in section 3; otherwise treat "
        "that entry as one whose `flag` is `null`. When each entry has a "
        "`flag`, is a `merge_hold`, or is `base_moved`, send “approved at "
        "`<full-sha>`, ready to merge”,",
        "Name in every report of an approval each entry that a `ci-exception` "
        "covers, the local result when a `flag` rests on it, and each start "
        "of a final run without a result. When any other entry is left, do "
        "not call the approved PR ready to merge, and give the same lists in "
        "the report:",
        "- When a pending check or a workflow run that has not completed is "
        "among the entries left (`ci_check` with the `result` `pending`, or "
        "`ci_run`), send “approved at `<full-sha>`, checks still pending” at "
        "once, name every other entry left, and go on with point 1 below. "
        "Carry out a Developer instruction to merge that arrives in between "
        "as for `merge`.",
        "- Otherwise name each entry left, and go on with the points below. "
        "Handle the entries of `merge_blockers` in this order, after such a "
        "report and before a merge.",
        # REV-5 of PR #280: a covered entry is no reason to wait, and one
        # covered entry says nothing about another.
        "Points 1 to 3 are only about an entry that nothing covers: its "
        "`flag` is `null`, or it is `--accept-local-ci` while the local pass "
        "does not count. For a covered entry, do not wait, fix, or rerun "
        "anything, and ask the Developer nothing.",
        "After each wait, each rerun, each local run, and each final run, "
        "read `status` again, act on its `next_action`, and look at every "
        "entry and its `flag` anew before you repeat a step or send a report:",
        "1. **Pending.** While such a check is pending or such a run has not "
        "completed, wait with `magi-squad pr checks --pr <PR> --wait 300 "
        "--json`, giving the shell command a timeout longer than the wait. "
        "When the configuration has `local_ci`, apply “Using a local CI run” "
        "(section 3) during this wait. Read `status` after each run of the "
        "command, also when `head_changed` is true or the returned `head` is "
        "not the approved head, and wait again only while such an entry is "
        "left.",
        "The command does not wait once a check has failed: when the "
        "failure is allowed, or cannot be fixed or rerun, read `status` "
        "again every few minutes instead, until no such entry is left. A "
        "`required_check` whose `result` is `null` while a run has not "
        "completed belongs here too, because its job may still start.",
        "2. **Failed.** A failed check that nothing covers is a defect. Fix "
        "it and have the new head reviewed, or rerun it when the rules of "
        "section 3 allow it, and then go on with point 1. When neither is "
        "possible, for example because the fix is outside the Task, report "
        "it to the Developer and wait.",
        "3. **`required_check`, `ci_unavailable`, `ci_none`.** Report the "
        "entry, with its `message`, to the Developer with exactly one "
        "recommended option, and wait. To allow the merge anyway, the "
        "Developer says so, and you record a `ci-exception` (section 7).",
        "4. **The other kinds.** Reply on the threads of "
        "`unaddressed_findings`; a `merge_hold` needs the Developer's "
        "release, as above; a `final_run` entry is handled as “The final run” "
        "below says; `base_moved` is handled as “Updating an approved branch” "
        "below says, without a first try of `pr merge`; after `not_approved` "
        "or `not_open`, act on `next_action`.",
        "proceed without another confirmation once every entry has a `flag` "
        "that counts, apart from a moved base that the Developer accepted.",
        "Run `pr merge` with the options that `merge_blockers` names as "
        "`flag`, with `--accept-local-ci` only while the local pass counts "
        "under “Using a local CI run” in section 3, and with "
        "`--accept-moved-base` only when the Developer accepted the moved "
        "base.",
        "After a refusal, read `status` again and handle its entries.",
        # REV-10 of PR #280.
        "If `merge_blockers` lists `base_moved` or `pr merge` refuses "
        "because the base moved, and the Developer has not accepted the "
        "moved base, follow “Updating an approved branch” below.",
    ),
    ("squad-implementer", "9. Manual intervention"): (
        "A standing instruction, a `task-approval`, a `hold-release`, a "
        "`ci-exception`, and a `final-run` never authorize continuation.",
    ),
    ("squad-reviewer", "3. Read the PR first"): (
        "decisions whose `kind` is `task-approval`, `hold-release`, "
        "`ci-exception`, or `final-run` are records; none of them is a design "
        "decision, lifts a stop, or settles `needs_decision`.",
    ),
    ("squad-reviewer", "5. Two-axis review"): (
        "In every review, an early start or not, and after the wait that "
        "applies to it, name every check that is still pending and every "
        "exempted check with `--required-check`, and every run still in "
        "`unfinished_runs` in the text of Evidence (section 7).",
        "give the answer to `review post` as `--local-ci \"accepted, "
        "<reason>\"` or `--local-ci \"not accepted, <reason>\"`.",
    ),
    ("squad-reviewer", "7. Publish one review"): (
        "In every review, an early start or not, and after the wait that "
        "applies to it (section 5), give `review post` the option "
        "`--required-check <name>` once for each check that is still pending "
        "or exempted, with the `name` that `ci.checks` gives. Give it also "
        "for each job that you rely on and that has no check yet, when you "
        "can tell the name that the forge will show. `pr merge` refuses "
        "until each of these checks has passed; a skipped or a missing one "
        "refuses too. When there is no such check, leave the option out.",
        "The text of Evidence says what the option cannot: each job that "
        "you rely on and whose name you cannot tell, the `id` of each run "
        "still in `unfinished_runs`, what asks for each result (the "
        "criterion or the guidance, when one does), and, for an exempted "
        "failure, what shows that the change did not cause it.",
        "every review gives `review post` the option `--local-ci` with its "
        "answer, on one line.",
        "With an accepted local run, the text of Evidence says of each "
        "pending check that it must pass or be covered by a local pass, and "
        "the summary of an approving review says the same.",
        "[--required-check <name>]... [--local-ci <text>]",
    ),
}
# The same rules in the sections of the specification on the two skills.
SPEC_RULES = {
    ("### 12.2 ", "7. **Needs-human", "8. **Approval"): (
        "**`ci-exception` (#272)** needs the Developer's own words about "
        "these entries at this commit; a standing merge instruction, a "
        "general wish to merge, and a permission for an earlier head are "
        "not such words. `--ci-exception` names a file with exactly the "
        "entries that the Developer allowed, copied from `merge_blockers`, "
        "and `--head` the full SHA; a second one for the same head repeats "
        "what the first one allowed. The Implementer never adds `pr_checks` "
        "to the configuration on its own judgement.",
    ),
    ("### 12.2 ", "3. **Request a review", "4. **Asynchronous handoff"): (
        "The Implementer confirms them by giving `pr merge` the option "
        "`--accept-local-ci` (§7.10, #272).",
    ),
    ("### 12.2 ", "8. **Approval and merge", "**Review before merge"): (
        "For `merge`, handle the entries of `merge_blockers` in `status "
        "--json` in the order of §7.10, “CI before merging”, which waits "
        "for, fixes, and asks about only entries that nothing covers (#272), "
        "and run `pr merge` from the primary checkout without another "
        "confirmation, with the options that the entries name as `flag`, "
        "with `--accept-local-ci` only while the local pass counts under "
        "rule 3 (#236), and with `--accept-moved-base` only when the "
        "Developer accepted the moved base. After a refusal, read `status` "
        "again.",
        "A local pass that counts there, at the approval or later, covers "
        "only the entries that name `--accept-local-ci`: the Implementer "
        "reports “approved at `<full-sha>`, ready to merge” only when the "
        "condition above holds for every entry, with the same lists, and "
        "names the local result (#236, #272).",
    ),
    ("### 12.3 ", "5. **Two-axis review", "6. **Severity"): (
        "In every review, an early start or not, and after the wait that "
        "applies to it, the Reviewer names every check that is still pending "
        "and every exempted check with `--required-check`, and every run "
        "still in `unfinished_runs` in the text of Evidence (rule 7, #272).",
    ),
    ("### 12.3 ", "6. **Severity", "7. **Publish"): (
        "Neither standing decision line, nor a `task-approval`, "
        "`hold-release`, `ci-exception`, or `final-run` decision, is a design "
        "decision",
    ),
}
# What the CLI does no longer: it reads the checks at the merge.
OLD_RULE = re.compile(
    r"never refuses a merge|no command refuses a merge|without gating"
    r"|without enforcing|neither enforces|never a gate|gate on its results"
    r"|does not gate on|reads neither `ci`")


class MergeChecksTextTests(unittest.TestCase):
    def test_each_rule_stands_in_its_section_in_order(self) -> None:
        for (skill, title), rules in RULES.items():
            text = flat(section(
                packaged_skill(skill).decode(), f"\n## {title}\n", "\n## "))
            place = 0
            for rule in rules:
                with self.subTest(skill=skill, title=title, rule=rule[:60]):
                    self.assertEqual(text.count(rule), 1)
                    self.assertGreaterEqual(text.index(rule), place)
                    place = text.index(rule)

    def test_the_specification_states_the_same_rules(self) -> None:
        spec = flat((PROJECT_ROOT / "docs/magi-squad-spec.md").read_text())
        for (part, start, end), rules in SPEC_RULES.items():
            text = section(section(spec, part, "\0"), start, end)
            for rule in rules:
                with self.subTest(part=part, start=start):
                    self.assertEqual(text.count(rule), 1)

    def test_the_merge_no_longer_rests_on_the_summary(self) -> None:
        text = flat(section(packaged_skill("squad-implementer").decode(),
                            "\n## 8. ", "\n## "))
        self.assertNotIn("`ci.summary`", text)

    def test_no_text_says_that_the_merge_ignores_the_checks(self) -> None:
        # The history says what was true: docs/decisions and docs/releases.
        paths = [PROJECT_ROOT / name for name in (
            "README.md", "GLOSSARY.md", "AGENTS.md")]
        paths += (PROJECT_ROOT / "docs").glob("*.md")
        paths += (PROJECT_ROOT / "docs/agents").glob("*.md")
        for suffix in ("*.py", "*.md"):
            paths += (PROJECT_ROOT / "src").rglob(suffix)
        self.assertGreater(len(paths), 25)
        for path in paths:
            with self.subTest(path=str(path.relative_to(PROJECT_ROOT))):
                text = re.sub(r"\s+(?:# )?", " ", path.read_text())
                self.assertEqual(OLD_RULE.findall(text), [])

    def test_the_specification_names_each_entry_and_option(self) -> None:
        spec = (PROJECT_ROOT / "docs/magi-squad-spec.md").read_text()
        for kind in ("not_approved", "unaddressed_findings", "not_open",
                     "merge_hold", "base_moved", *CI_ENTRY_FIELDS):
            with self.subTest(kind=kind):
                self.assertEqual(spec.count(f"\n  | `{kind}` | "), 1)
        self.assertIn("\n| `pr_checks` (#272) | string | absent | ", spec)

    def test_the_readme_says_when_to_add_pr_checks(self) -> None:
        text = flat((PROJECT_ROOT / "README.md").read_text())
        self.assertIn(
            "add `\"pr_checks\": \"none\"` to `.agent-squad/config.json` by "
            "hand there, after every machine that uses this file has the "
            "new CLI, because an older one refuses the file.", text)


if __name__ == "__main__":
    unittest.main()
