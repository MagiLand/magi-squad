"""The final run in both skills and in the documents (#273)."""

import unittest

from tests._support import PROJECT_ROOT, add_src_to_path, flat, section

add_src_to_path()

from magi_squad.skills import packaged_skill  # noqa: E402

# Each point of parts G and H of the Task by the skill and the section that
# holds it, in order.
SKILLS = {
    ("squad-implementer", "2. Implement and publish"): (
        "What the script of `final_run` or `local_ci` installs in the copy "
        "that `pr final-run` or `pr local-ci` makes for it is an exception, "
        "because the command removes the copy.",
    ),
    ("squad-implementer", "4. Asynchronous handoff"): (
        "A wait for CI that section 3 or section 8 asks for, or for the end "
        "of a final run (section 8), is no such moment: finish it first.",
    ),
    ("squad-implementer", "7. Human decisions and Task amendments"): (
        "- `ci-exception`: the Developer allows the merge although CI "
        "entries of `merge_blockers`, or its `final_run` entry, block it "
        "(below). - `final-run`: the Developer allows one more final run "
        "(section 8) after a failure (below).",
        "`task-approval`, `hold-release`, `ci-exception`, and `final-run` "
        "are records: like a standing instruction, none of them lifts a stop "
        "or settles `needs_decision`.",
        "The one exception is a `final_run` entry: words about it at an "
        "earlier commit of the same approval, which is the reviewed commit "
        "or a base update of it, hold until the next result of a final run.",
        "For a `final_run` entry the latest one for any commit of the same "
        "approval counts, and only until the next result: a new one at a "
        "base update therefore repeats the `final_run` entry of an earlier "
        "one, but only while the `flag` of that entry is "
        "`--accept-ci-exception`, that is, while the earlier one still "
        "covers it.",
        "`magi-squad decision post --as implementer --pr <PR> --finding none "
        "--kind final-run --recommendation <value> --head <full-sha> --body "
        "<file>`, with the PR's head and a body file that quotes the "
        "Developer. The permission ends with the next result of a final run. "
        "It never lets `pr merge` go on, and it is no instruction to merge.",
    ),
    ("squad-implementer",
     "8. Approval, review before merge, and finishing"): (
        "Name in every report of an approval each entry that a "
        "`ci-exception` covers, the local result when a `flag` rests on it, "
        "and each start of a final run without a result.",
        "- When only a `final_run` entry is left, send the report that “The "
        "final run” below gives, and go on with point 4 below.",
        "a `final_run` entry is handled as “The final run” below says;",
        "After a final run whose script failed and whose result could not be "
        "posted, an earlier `ci-exception` does not count (“The final run” "
        "below).",
        "This part applies only when `final_run` in `status --json` is not "
        "`null`.",
        # Point 1: when to run.
        "Handle the CI entries first, by points 1 to 3 above. Then run the "
        "command as soon as `merge_blockers` lists a `final_run` entry with "
        "the `flag` `null`, and each other entry is a `merge_hold`, is "
        "`base_moved`, or has a `flag` that counts, `--accept-local-ci` only "
        "while the local pass counts.",
        "Start no run while a `ci-exception` that still counts covers the "
        "`final_run` entry, because a failure would end the Developer's "
        "permission. Do not wait for a merge instruction or for the release "
        "of a hold, and do not ask the Developer.",
        # Point 2: the order with a base update.
        "An update always needs the conditions of “When to update” below.",
        "- **No result, and CI has passed at the present head,** or its "
        "entries have a `flag` that counts: run first, then update. When the "
        "script is missing at the head, “After a refusal” below holds. - "
        "**No result, and CI has not passed there:** a failed check that "
        "nothing covers comes first, as “CI entries at the approved head” "
        "below says. Otherwise update first, and run at the new head once CI "
        "has passed there. While the conditions of an update do not hold, "
        "handle the CI entries first, as without a moved base. - **A failure "
        "that the change caused:** fix it, as “After `failed`” says. - **Any "
        "other failure,** also one that could not be posted, **or a missing "
        "result whose cause cannot be removed,** and the Developer has not "
        "answered: leave the branch as it is, report, and wait. - **The "
        "Developer allowed another run:** update first when the conditions "
        "of an update hold, so that the run also tests the new base. "
        "Otherwise run now, at the present head. - **The Developer allowed "
        "the merge without a pass:** the entry has a `flag`, and it no "
        "longer matters for the update.",
        "A CI entry needs no wait before an update, because the checks run "
        "again at the new head.",
        "That does not hold for a `final_run` entry, whose record carries "
        "over.",
        # Point 3: while it runs.
        "Give the shell command a time limit that fits the script, or run it "
        "in the background, because the command itself sets none. Wait for "
        "its end before you end your turn, as for CI. Push nothing "
        "meanwhile.",
        "do not report a run that is still going as one without a result.",
        # Point 4: the reports.
        "With `next_action` `approved`, send “approved at `<full-sha>`, "
        "final run under way” in place of “ready to merge”, with the same "
        "lists, before the run starts. Send “approved at `<full-sha>`, ready "
        "to merge” when the entry is gone or covered. With `next_action` "
        "`merge`, or once the Developer has given the merge instruction in "
        "another way and any hold is released, also when that happens during "
        "the run, send neither of the two: run `pr merge` when nothing else "
        "blocks it, as after a base update. While a check is pending, "
        "“checks still pending” stays the report.",
        # Point 5: after a failure.
        "Every report of an approval and the final report name each start "
        "without a result, from `without_result`.",
        "**After `failed`.** Read the log, whose path is in the output of "
        "the command.",
        "When the change caused the failure, fix it and have the new head "
        "reviewed. Otherwise report what failed, and why the change is not "
        "the cause, with exactly one recommended option, either one more run "
        "or the merge without a pass, and wait.",
        "Record the answer as section 7 says: `--kind final-run` for one "
        "more run, `--kind ci-exception` for the merge without a pass.",
        "Neither is an instruction to merge.",
        # Point 6: after an end without a result.
        "Read `status` first, and use the result of this run when it is "
        "there. It is there only when `record` in `final_run` is another one "
        "than before the run:",
        "- When the error says that the script failed, treat it as `failed`, "
        "as above, although the tool has no failure on record and would "
        "start another run. An earlier `ci-exception` does not count then, "
        "even while the entry's `flag` is `--accept-ci-exception`: do not "
        "merge on it, and record the Developer's new answer. This also holds "
        "against section 12, which repeats a command whose write did not "
        "land. - In every other case remove the cause, such as a time limit "
        "that is too short, and run the command again without asking. When "
        "the cause cannot be removed, report it with exactly one recommended "
        "option and wait.",
        # Points 7 and 8: refusals, and exit 3.
        "- `already_running`: run the command again every few minutes.",
        "- `script_missing`: when the base branch has the script and the "
        "conditions of an update hold, make the update first. When only the "
        "merge instruction or the release of a hold is missing for that, say "
        "so in the report of the approval and wait for it. Otherwise report "
        "the missing script with exactly one recommended option and wait. - "
        "Every other kind: read `status` and act on it.",
        "**Exit 3.** The result counts. Report the path that was left,",
        # Point 9: never.
        "Never use `pr rerun` for a final run, and never add `final_run` to "
        "the configuration or change it there on your own judgement.",
        "A `final_run` entry may be listed too: “The order with a base "
        "update” above says when the update still waits for it.",
        "only for a `final_run` entry does a `ci-exception` count until the "
        "next result.",
        "- When `final_run` in `status --json` is not `null`, “The order "
        "with a base update” above decides about the run after the approval.",
        "the final run (its result and commit, the operating system from its "
        "comment, each start without a result, and each permission that was "
        "used, or that none was needed),",
    ),
    ("squad-implementer", "9. Manual intervention"): (
        "A standing instruction, a `task-approval`, a `hold-release`, a "
        "`ci-exception`, and a `final-run` never authorize continuation.",
    ),
    ("squad-implementer", "12. Forge failures"): (
        "- For `pr final-run`, “After an end without a result” in section 8 "
        "applies in place of these steps. Never repeat it when its error "
        "says that the script failed, although the result did not land.",
    ),
    ("squad-reviewer", "3. Read the PR first"): (
        "decisions whose `kind` is `task-approval`, `hold-release`, "
        "`ci-exception`, or `final-run` are records;",
    ),
    ("squad-reviewer", "5. Two-axis review"): (
        "Because it comes after the approval, a missing final run is no "
        "finding, and you do not run it. A failed one at an earlier commit, "
        "which a comment on the pull request records, is evidence like any "
        "other. When the change touches the script that `final_run` names, "
        "review it as the check that this and later pull requests have to "
        "pass.",
    ),
}
# One sentence for each place that part J of the Task names.
SPEC = (
    ("### 3.4 ", "### 3.5 ",
     "| Final run | A run of the script of `final_run` (§9)"),
    ("### 3.4 ", "### 3.5 ",
     "| Approved chain | While all approval conditions of §7.10 hold,"),
    ("### 3.4 ", "### 3.5 ",
     "| Exempt file | A file that a pattern of `final_run.skip_paths` "
     "matches and none of `final_run.skip_exceptions` does"),
    ("### 4.1 ", "### 4.2 ",
     "alone may allow another final run after a failed one, or a merge "
     "without a passed one (§7.10, #273);"),
    ("### 4.2 ", "### 4.3 ",
     "runs the script that it names after an approval with `pr final-run`"),
    ("### 4.4 ", "## 5. ",
     "The same holds for the script of `final_run` and `pr final-run` "
     "(#273), except that no line of its output is published."),
    ("### 5.1 ", "### 5.2 ",
     "The lock file of `pr local-ci` and `pr final-run`"),
    ("### 5.3 ", "### 5.4 ",
     "what the script of `final_run` or `local_ci` installs in the copy "
     "that its command makes is an exception,"),
    ("### 5.3 ", "### 5.4 ",
     "so the two commands never run at the same time for one PR; its log is "
     "`final-run-<full-sha>-<random>.log` (#273)."),
    ("### 5.6 ", "## 6. ",
     "The one lock is that of a running `pr local-ci` or `pr final-run`"),
    ("### 6.5 ", "### 6.6 ",
     "in `pr local-ci` and `pr final-run`, clone the local repository"),
    ("### 6.6 ", "### 6.7 ",
     "The decision whether a final run is needed (§7.9, #273) uses the same "
     "rules"),
    ("### 7.1 ", "### 7.2 ",
     "AGENT_SQUAD/0.5.0 FINAL_RUN head=<full-sha> "
     "result=<started|passed|failed>"),
    ("### 7.1 ", "### 7.2 ",
     "A `LOCAL_CI` line never counts as a final run, and a `FINAL_RUN` line "
     "never counts as a local pass."),
    ("### 7.6 ", "### 7.7 ",
     "So a permission about the final run holds across base updates and "
     "ends with the next result;"),
    ("### 7.6 ", "### 7.7 ",
     "Two states ask for it: `result` in `final_run` (§7.9) is `failed` and "
     "`another_run_allowed` is `false`; or the latest start on the approved "
     "chain has no result and is newer than every `final-run` decision "
     "there."),
    ("### 7.6 ", "### 7.7 ",
     "a `ci-exception`, and a `final-run` leave it in force."),
    ("### 7.7 ", "### 7.8 ",
     "`ci-exception`, `final-run`, and a decision on a finding are excluded:"),
    ("### 7.9 ", "### 7.10 ",
     "| `another_run_allowed` | `true` when `result` is `failed` and a "
     "`final-run` decision (§7.6) for a commit of the approved chain is "
     "newer than every comment with a result there,"),
    ("### 7.9 ", "### 7.10 ",
     "| `final_run` | a final run is needed and its `result` is not "
     "`passed` (#273)."),
    ("### 7.9 ", "### 7.10 ",
     "and never `--accept-local-ci` (#273)."),
    ("### 7.10 ", "## 8. ",
     "except that a `ci-exception` still covers a `final_run` entry (§7.6, "
     "#273)."),
    ("### 7.10 ", "## 8. ",
     "A `final_run` entry comes after the CI entries, as “Final run” below "
     "says."),
    ("### 7.10 ", "## 8. ",
     "and `pr merge` refuses while the run is needed and has not passed, "
     "unless a `ci-exception` covers the entry."),
    ("### 7.10 ", "## 8. ",
     "With `final_run` in the configuration, “Final run” above gives the "
     "order of the run and the update."),
    ("### 7.10 ", "## 8. ",
     "each start without a result, and each permission that was used, or "
     "that none was needed (#273),"),
    ("### 8.8 ", "### 8.9 ",
     "a wait for CI or for the end of a final run (#273) is no such moment."),
    ("## 9. ", "## 10. ",
     "| `final_run` (#273) | object | absent |"),
    ("### 10.1 ", "### 10.2 ",
     "or `pr final-run` refused a final run (§10.2, #273)."),
    ("### 10.2 ", "### 10.3 ",
     "`merge_blocked`, `merge_blockers` has an entry with the `flag` `null` "
     "that is not `final_run`, `merge_hold`, or `base_moved`, naming each;"),
    ("### 10.2 ", "### 10.3 ",
     "also while its checks are pending or its final run is outstanding "
     "(#273)."),
    ("### 10.4 ", "## 11. ",
     "the final run through `final_run` in `status --json` (#273),"),
    ("2. **Implementation workflow", "3. **Request a review",
     "installs in the copy that its command makes is an exception (§5.3, "
     "#273)."),
    ("7. **Needs-human", "8. **Approval",
     "Words about a `final_run` entry at an earlier commit of the approved "
     "chain (§3.4) hold until the next result,"),
    ("8. **Approval and merge [adapted]", "**Review before merge",
     "the Implementer handles a `final_run` entry as “Final run” in §7.10 "
     "says, after the CI entries:"),
    ("9. **Manual-intervention", "10. **",
     "`ci-exception`, nor `final-run` lifts a stop."),
    ("12. **Forge failure", "### 12.3 ",
     "never repeats a run whose script failed when only its result did not "
     "land (#273)."),
    ("5. **Two-axis review [adapted]", "6. **",
     "a final run follows the approval, so a missing one is no finding, and "
     "the Reviewer does not run it."),
    ("6. **Severity and follow-up policy", "7. **Publish",
     "`hold-release`, `ci-exception`, or `final-run` decision, is a design "
     "decision or permission"),
    ("## 14. ", "## 15. ",
     "| Final run interrupted or killed (#273) |"),
    ("## 14. ", "## 15. ",
     "| Final run comment not confirmed by the forge (#273) |"),
    ("## 15. ", "## 16. ",
     "`pr final-run` does the same with its copy and its logs (#273)."),
    ("### 16.1 ", "### 16.2 ",
     "- a final run (#273): the configuration takes"),
    ("### 16.2 ", "### 16.3 ",
     "- a final run (#273), on each fake through the CLI,"),
    ("### 18.2 ", "## 19. ",
     "- that a final run tests what the repository needs,"),
    ("## 19. ", "## 20. ",
     "and `pr final-run`, with which it runs the repository's own script "
     "there after the approval, #273)"),
    ("### 4.2 ", "### 4.3 ",
     "where a final run that is needed has its own place in the order "
     "(#273);"),
    ("### 5.3 ", "### 5.4 ",
     "`reviewer launch` creates it, or `pr local-ci` or `pr final-run`"),
    ("### 7.1 ", "### 7.2 ",
     "followed by one blank line and a second line that names the script, in "
     "ASCII: ```text Final run: {\"script\": \"<path>\"} ```"),
    ("### 7.1 ", "### 7.2 ",
     "and so does a `FINAL_RUN` line (#273)."),
    ("### 7.1 ", "### 7.2 ",
     "The second line is valid when exactly one blank line stands before it, "
     "it is in ASCII,"),
    ("### 7.6 ", "### 7.7 ",
     "| `final-run` | The Developer allows one more final run (#273) |"),
    ("### 7.6 ", "### 7.7 ",
     "No other kind takes `--ci-exception`, and only `final-run` also takes "
     "`--head`."),
    ("### 7.6 ", "### 7.7 ",
     "The permission ends with the next result of a final run, whatever "
     "script it names, and it never lets `pr merge` go on."),
    ("### 7.6 ", "### 7.7 ",
     "`task-approval`, `hold-release`, `ci-exception`, and `final-run` are "
     "*records*, as standing instructions are:"),
    ("### 7.9 ", "### 7.10 ",
     "(4) otherwise needed. A pass at a commit that the local repository "
     "does not have does not count for rule 3, and the commit is not "
     "fetched. A failed Git call makes the run needed"),
    ("### 7.10 ", "## 8. ",
     "- **When.** After the CI entries are handled, the Implementer runs `pr "
     "final-run` as soon as `merge_blockers` lists a `final_run` entry with "
     "the `flag` `null`"),
    ("### 7.10 ", "## 8. ",
     "- **With a moved base.** An update needs the conditions of “Moved "
     "base” below. Without a result, the run comes first when CI has passed"),
    ("### 7.10 ", "## 8. ",
     "the Implementer reports “approved at `<full-sha>`, final run under "
     "way” before the run starts,"),
    ("### 7.10 ", "## 8. ",
     "It records the answer as a `final-run` or a `ci-exception` decision "
     "(§7.6). Neither is an instruction to merge."),
    ("### 7.10 ", "## 8. ",
     "When the error of the command says that the script failed, it treats "
     "the run as failed,"),
    ("### 7.10 ", "## 8. ",
     "On `script_missing`, when the base branch has the script, the update "
     "comes first once its conditions hold,"),
    ("### 7.10 ", "## 8. ",
     "`pr rerun` is never used for a final run,"),
    ("## 9. ", "## 10. ",
     "\"final_run\": { \"script\": \"scripts/final-run\","),
    ("### 10.2 ", "### 10.3 ",
     "`already_running`, another `pr local-ci` or `pr final-run` for the PR "
     "is still going (#273)."),
    ("### 10.2 ", "### 10.3 ",
     "for a `final-run`, the line `Final run permission:` in that place, "
     "from `--head` (#273);"),
    ("### 10.2 ", "### 10.3 ",
     "`final-run` in each case of §7.6);"),
    ("### 10.2 ", "### 10.3 ",
     "a final run is needed and has not passed, and no permission of the "
     "Developer covers that (exit 4, §7.9, #273);"),
    ("### 10.2 ", "### 10.3 ",
     "`local_ci` (#236), `final_run` (#273), capabilities,"),
    ("## 14. ", "## 15. ",
     "and `pr final-run` is not run again when its script failed (#273) |"),
    ("### 7.1 ", "### 7.2 ",
     "A comment whose `head` has another length than the IDs of the "
     "repository is malformed."),
    ("### 7.10 ", "## 8. ",
     "uses the result of this run when it is there, which is so only when "
     "`record` (§7.9) is another one than before the run."),
    ("## 14. ", "## 15. ",
     "uses the result of this run when it is there, not that of an earlier "
     "one;"),
)
DOCUMENTS = {
    "docs/events.md": (
        "`closing-pass`, `ci-exception`, or `final-run`;",
    ),
    "README.md": (
        "`pr merge` then refuses until this *final run* has passed.",
        "“ready to merge” and the merge wait until it has passed or you "
        "allowed the merge without it.",
        "and `pr final-run`, which runs a script of yours there after the "
        "approval.",
        "`final-run` for one more final run after a failure,",
        "- `AGENT_SQUAD/0.5.0 FINAL_RUN head=<full-sha> "
        "result=<started|passed|failed>` records the start or the result of "
        "a final run,",
        "or `pr final-run` refused a final run |",
        "| `pr final-run` | Run the repository's own script (`final_run`)",
        "the command also refuses while a final run is needed and has not "
        "passed.",
    ),
    "GLOSSARY.md": (
        "**Final run**: A run of the script that the repository names for "
        "it,",
        "which may stand in for checks that no runner has taken. It is not "
        "a final run.",
        "and, where one is needed and has not passed yet, for a final run.",
    ),
    "AGENTS.md": (
        "**After the approval, when `final_run` in `status --json` has a "
        "value**, the run is `magi-squad pr final-run`,",
        "**After the approval, while `final_run` is `null` or missing**,",
        "Nobody runs `make test` before a review,",
    ),
}


class FinalRunTextTests(unittest.TestCase):
    def test_the_skills_state_each_point_in_order(self) -> None:
        for (skill, name), sentences in SKILLS.items():
            text = flat(section(
                packaged_skill(skill).decode(), f"## {name}", "\n## "))
            at = 0
            for sentence in sentences:
                with self.subTest(skill=skill, section=name,
                                  sentence=sentence):
                    self.assertIn(sentence, text)
                    self.assertGreaterEqual(text.find(sentence, at), at)
                    at = max(at, text.find(sentence))

    def test_the_specification_states_the_rule_at_each_place(self) -> None:
        spec = (PROJECT_ROOT / "docs/magi-squad-spec.md").read_text()
        for start, end, rule in SPEC:
            if start[0].isdigit():
                part = (
                    "### 12.3 " if "7. **Publish" == end
                    or "Two-axis" in start else "### 12.2 ")
                text = section(spec, "\n" + part, "\0")
            else:
                text = spec
            with self.subTest(start=start, rule=rule[:60]):
                self.assertEqual(
                    flat(section(text, "\n" + start, "\n" + end)).count(rule),
                    1)

    def test_the_other_documents_state_it(self) -> None:
        for name, rules in DOCUMENTS.items():
            text = flat((PROJECT_ROOT / name).read_text())
            for rule in rules:
                with self.subTest(name=name, rule=rule[:60]):
                    self.assertEqual(text.count(rule), 1)


if __name__ == "__main__":
    unittest.main()
