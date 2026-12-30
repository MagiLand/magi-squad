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
        "- `ci-exception`: the Developer allows the merge although CI "
        "entries of `merge_blockers` block it (below).",
        "`task-approval`, `hold-release`, and `ci-exception` are records: "
        "like a standing instruction, none of them lifts a stop or settles "
        "`needs_decision`.",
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
        "Never add `pr_checks` to the configuration on your own judgement.",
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
        "- While a check is pending or a workflow run has not completed "
        "(`ci_check` with the `result` `pending`, or `ci_run`), send "
        "“approved at `<full-sha>`, checks still pending” at once,",
        "- Otherwise name each entry that blocks,",
        "1. **Pending.** While a check is pending or a run has not "
        "completed, wait with `magi-squad pr checks --pr <PR> --wait 300 "
        "--json`,",
        "apply “Using a local CI run” (section 3) during this wait.",
        "That command does not wait once a check has failed: when the "
        "failure is allowed, or cannot be fixed or rerun, read `status` "
        "again every few minutes until nothing is pending. A "
        "`required_check` whose `result` is `null` while a run has not "
        "completed belongs here too,",
        "2. **Failed.** A failed check is a defect. Fix it and have the new "
        "head reviewed, or rerun it when the rules of section 3 allow it, "
        "and then go on with point 1. When neither is possible, for example "
        "because the fix is outside the Task, report it to the Developer and "
        "wait.",
        "3. **`required_check`, `ci_unavailable`, `ci_none`.** Report the "
        "entry, with its `message`, to the Developer with exactly one "
        "recommended option, and wait.",
        "4. **The other kinds.**",
        "Run `pr merge` with the options that `merge_blockers` names as "
        "`flag`, and with `--accept-local-ci` only while the local pass "
        "counts under “Using a local CI run” in section 3.",
        "After a refusal, read `status` again and handle its entries.",
    ),
    ("squad-implementer", "9. Manual intervention"): (
        "A standing instruction, a `task-approval`, a `hold-release`, and a "
        "`ci-exception` never authorize continuation.",
    ),
    ("squad-reviewer", "3. Read the PR first"): (
        "decisions whose `kind` is `task-approval`, `hold-release`, or "
        "`ci-exception` are records; none of them is a design decision,",
    ),
    ("squad-reviewer", "5. Two-axis review"): (
        "Name every pending and exempted check with `--required-check`, and "
        "every run still in `unfinished_runs` in the text of Evidence "
        "(section 7).",
        "give the answer to `review post` as `--local-ci \"accepted, "
        "<reason>\"` or `--local-ci \"not accepted, <reason>\"`.",
    ),
    ("squad-reviewer", "7. Publish one review"): (
        "give `review post` the option `--required-check <name>` once for "
        "each check that is pending or exempted, with the `name` that "
        "`ci.checks` gives. Give it also for each job that you rely on and "
        "that has no check yet, when you can tell the name that the forge "
        "will show.",
        "The text of Evidence says what the option cannot: each job that "
        "you rely on and whose name you cannot tell, the `id` of each run "
        "still in `unfinished_runs`, what asks for each result (the "
        "criterion or the guidance, when one does), and, for an exempted "
        "failure, what shows that the change did not cause it.",
        "every review gives `review post` the option `--local-ci` with its "
        "answer, on one line.",
        "With an accepted local run, the text of Evidence says of each "
        "pending check that it must pass or be covered by a local pass,",
        "[--required-check <name>]... [--local-ci <text>]",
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
