"""Base updates in the Implementer skill and the documents (#250)."""

import unittest

from tests._support import PROJECT_ROOT, add_src_to_path, flat, section

add_src_to_path()

from magi_squad.skills import packaged_skill  # noqa: E402

# Each point of part F of the Task by the section that holds it, in order.
SKILL = {
    "2. Implement and publish": (
        "implement the requested scope and commit it; merge a moved base "
        "branch as “A moved base before a review” in section 3 says; run "
        "relevant tests, checks, and validation; and push the branch.",
    ),
    "3. Request review": (
        "Before each push of new commits that a review follows, commit your "
        "changes, because the merge starts from the last commit. Then fetch "
        "the base branch and, when it has commits that the PR branch does "
        "not hold, merge it into the PR branch as “How to merge the base "
        "branch” below says, so that one review covers both. Validate the "
        "result, commit what the validation makes you change, and push. This "
        "holds for the push before the first review, for fixes, for an "
        "amended Task, and for a change that follows from an answer. Do not "
        "rebase. Resolve conflicts within the Task, and report and wait when "
        "one needs a choice outside it. Merge once for each push: a base "
        "that moves after the push is no reason for another merge before the "
        "launch. A review at an unchanged head stays at that head. The push "
        "of a base update of an approved head follows section 8 instead.",
        # REV-11 of PR #282: Git overwrites ignored files in a merge.
        "So never run that merge in the issue worktree. Whenever you merge "
        "the base branch, here and in section 8, make the merge in a "
        "temporary worktree, which holds no local files, and fast-forward "
        "the issue worktree to the result.",
        # REV-12 of PR #282: Git deletes a checkout inside a worktree with it.
        "`<merge-dir>` is `<scratch_root>/issue-<N>/merge`, as an absolute "
        "path. When a detached worktree of these steps is left there from an "
        "attempt that was broken off, first remove it as “Before you remove "
        "it” below says, with `git worktree remove --force <merge-dir>`. "
        "When anything else is at that path, such as a folder, a link, or a "
        "worktree on a branch, leave it, report it to the Developer, and "
        "wait.",
        "1. In the issue worktree, with your changes committed and the base "
        "branch fetched, run `git worktree add --detach <merge-dir> HEAD`. "
        "2. In `<merge-dir>`, run `git merge --no-edit "
        "origin/<base-branch>`. Resolve and commit a conflict there. Read "
        "the full SHA of the result with `git rev-parse HEAD`. 3. In the "
        "issue worktree, run `git merge --ff-only --no-overwrite-ignore "
        "<full-sha>` with that SHA. Git refuses this when a local file is in "
        "the way, also an ignored one. Then leave the files and "
        "`<merge-dir>` as they are, report the paths that Git names to the "
        "Developer, and wait. Once that is settled, repeat this step.",
        "4. After the fast-forward, remove the worktree as “Before you "
        "remove it” says, with `git worktree remove <merge-dir>`. When Git "
        "refuses, do not force it: report that and wait.",
        "So directly before each of the two removals, run both of these "
        "checks: - `find <merge-dir> -mindepth 2 -name .git` prints nothing "
        "and exits 0; - no path that `git worktree list --porcelain` names "
        "lies inside `<merge-dir>`. It lies inside when one of its parent "
        "folders is the same folder as `<merge-dir>`, for the path as listed "
        "or as `realpath` resolves it. Compare the folders with `test <a> "
        "-ef <b>`, not by their spelling. A path that you cannot compare "
        "counts as inside; one whose folder is gone does not. When a check "
        "finds something or fails, or you cannot tell, remove nothing: "
        "report the paths to the Developer, and wait.",
        "4. The head is no base update of an approved commit: "
        "`approval.base_updates` in `status --json` is empty. No local pass "
        "counts at a base update (section 8).",
        "- the head is no base update, as condition 4 above says;",
    ),
    "5. Consume feedback from the PR": (
        "do not apply an old approval on your own judgement: `approval` in "
        "that output says whether it carried over to a base update (section "
        "8).",
        "After fixes, commit, merge a moved base branch (section 3), run "
        "relevant tests, push,",
        "up to the launch: commit, the merge of a moved base, tests, push,",
        "Do the work that the case needs, for example a change that an "
        "amended Task asks for, then run `budget extend`",
        "A merge of the moved base after an approval leads here only when it "
        "is no base update (section 8).",
        "In the second, somebody updated the approved branch on the forge: "
        "follow “An update made on the forge” in section 8 before any "
        "extension.",
    ),
    "7. Human decisions and Task amendments": (
        "make the change, commit it, merge a moved base branch (section 3), "
        "validate, push, and have the new head reviewed.",
        "When the amended Task needs a change to the code, make and commit "
        "it, merge a moved base branch, and validate before the push "
        "(section 3).",
    ),
    "8. Approval, review before merge, and finishing": (
        "When `base_moved` is among them and the merge instruction is given, "
        "“Updating an approved branch” below comes before the wait of point "
        "1, so that you do not wait for checks at a head that is about to be "
        "replaced.",
        "A head that is neither the reviewed commit nor a base update of it "
        "must be reviewed.",
        "`--accept-moved-base` remains the Developer's explicit choice.",
        # Point 2: when to update, and the CI entries.
        "Update the branch only when all of these hold. Otherwise leave it "
        "as it is, also while the approval waits for the Developer.",
        "- `approval.approved` is `true`, and `merge_blockers` lists "
        "`base_moved`. - The Developer has given the merge instruction, "
        "standing or later, and has not accepted the moved base. - Any hold "
        "is released, and the release is recorded. The `merge_hold` stays in "
        "`merge_blockers`, with the `flag` `--accept-merge-hold`; one whose "
        "`flag` is `null` is not released. - Besides `base_moved` and such a "
        "released `merge_hold`, `merge_blockers` lists only CI entries: "
        "`ci_check`, `ci_run`, `ci_unavailable`, `ci_none`, and "
        "`required_check`.",
        "- A failed check that nothing covers comes first, as point 2 above "
        "says. A fix for it is a new commit that needs a review. When the "
        "moved base already holds the fix, the update is the repair.",
        "- For any other CI entry, do not wait and ask nothing before the "
        "update, because the checks run again at the new head. A "
        "`ci-exception` or a local pass for the old head does not count "
        "there; only for a `final_run` entry does a `ci-exception` count "
        "until the next result. When an entry blocks the merge at the new "
        "head too, the points above apply to it anew.",
        "- When `final_run` in `status --json` is not `null`, “The order with "
        "a base update” above decides about the run after the approval. "
        "Otherwise, when the repository asks for another test run after the "
        "approval and CI has passed at the approved head, that run comes "
        "before the update. When CI has not passed there, the update comes "
        "first, and the run follows at the new head once CI has passed there.",
        # Point 3: the update.
        "1. Note `approval.reviewed_head`. 2. Fetch the base branch and "
        "merge it into the PR branch as “How to merge the base branch” in "
        "section 3 says, without changing anything in the merge. Do not "
        "rebase. When Git reports a conflict, "
        "resolve it within the Task, or report and wait when it needs a "
        "choice outside it. 3. Run what the repository asks for before every "
        "push, push, and update the report.",
        "4. Apply the hold rule to the whole PR, as after every push. A hold "
        "that the Developer has released stays released and withdraws "
        "nothing. 5. Read `status`. While `approval.approved` is `true`, "
        "start no review, do not run `budget extend`, and record no new "
        "release or merge instruction. Otherwise it is an ordinary new head: "
        "act on `next_action`. It needs a review, and a hold in that review "
        "needs a new release.",
        # Point 4: the checks after the push.
        "`next_action` can already be `merge` or `approved` before any check "
        "exists. First wait until checks appear, as in an early start: run "
        "`magi-squad pr checks --pr <PR> --wait 30 --json`, giving the shell "
        "command a timeout longer than the wait, and repeat it while "
        "`summary` is `none`, at most ten times. Only then treat `ci_none`, "
        "or a `required_check` whose `result` is `null`, as point 3 above "
        "says. Then handle the entries of `merge_blockers` by the points "
        "above.",
        # Point 7: local CI.
        "Run no `pr local-ci` at a base update, because no local pass counts "
        "there. When the configuration has `local_ci` and a check has waited "
        "for a runner for `wait_minutes`, tell the Developer once that no "
        "local pass counts here, and go on waiting.",
        # Points 5 and 6: the merge, and a base that moves again.
        "The instruction to merge still holds. When nothing else blocks, run "
        "`pr merge` without a new report “ready to merge”, also when "
        "`next_action` is `approved`, and with `--accept-merge-hold` for the "
        "released hold. The exception: when the hold rule finds an item that "
        "the Developer has not released, withdraw a standing instruction, "
        "report, and wait. When `base_moved` is listed again, start again at "
        "“When to update”.",
        # Point 8: an update made on the forge.
        "**An update made on the forge**, for example with an “Update "
        "branch” button. The issue worktree is then behind the PR head, so "
        "the approval does not hold yet, and `next_action` is `push`, or "
        "`checkpoint` or `needs_decision` when the review budget is used up. "
        "Report the update, recommend a fast-forward of the issue worktree "
        "to the PR head, and wait. When the Developer agrees, run "
        "`git merge --ff-only --no-overwrite-ignore <full-sha>` in the issue "
        "worktree, with the PR head that the Developer agreed to, and read "
        "`status` again. The approval then "
        "counts when the head is a base update. When Git refuses, for "
        "example because a local file is in the way, leave everything as it "
        "is, report it, and wait.",
        # Point 9: the final report.
        "the reviewed commit and the number of base updates after it "
        "(`approval` in the last `status` before the merge),",
        # Point 10: a merge made outside the loop.
        "Read `status` before that, because the cleanup removes what "
        "`status` needs to recognize a base update; when that read fails, "
        "run the cleanup anyway.",
        "When `merged_head` is known and differs from it, say that the "
        "difference is only "
        "base updates if the `status` from before the cleanup had "
        "`approval.approved` `true` and `target.head` equal to "
        "`merged_head`. Otherwise say that `status` did not show the merged "
        "head as approved.",
    ),
}
# One sentence for each place in the specification that part G names.
SPEC = (
    ("### 3.1 ", "### 3.2 ", "it carries over to a base update (§7.10)"),
    ("### 3.2 ", "### 3.3 ", "The one exception is a base update (§3.4)"),
    ("### 3.4 ", "### 3.5 ", "| Base update | A head that only merges"),
    ("### 3.4 ", "### 3.5 ", "or whose commit the PR head is a base update"),
    ("### 4.2 ", "### 4.3 ", "into an approved branch only when nothing but "
     "the moved base and the CI checks stands between it and the merge"),
    ("### 6.3 ", "### 6.4 ", "is in no reviewed scope (#250)"),
    ("### 6.5 ", "### 6.6 ", "before a push that a review follows, and for "
     "an approved branch under the conditions of “Moved base” in §7.10"),
    ("### 6.5 ", "### 6.6 ", "fast-forward the issue worktree to the PR "
     "head after somebody updated the branch on the forge"),
    ("### 7.8 ", "### 7.9 ", "into an approved head that is no base update"),
    ("### 7.9 ", "### 7.10 ", "`not_carried`, one sentence that names the "
     "first commit, seen from the head, that is no base update, and why"),
    ("### 7.9 ", "### 7.10 ", "at any other head, the head does not contain "
     "the base tip (#250)"),
    ("### 7.9 ", "### 7.10 ", "which needs the latest tagged review at the "
     "current head (#250)"),
    ("### 7.10 ", "## 8. ", "or the PR head is a base update of it (below, "
     "#250);"),
    ("### 7.10 ", "## 8. ", "6. `pr_checks` (§9) is not `none`, because "
     "nothing would then test the combined code."),
    ("### 7.10 ", "## 8. ", "A base update is no review, so a release "
     "recorded before or after it counts there (#250)."),
    ("### 7.10 ", "## 8. ", "“Moved base” below comes before the wait of "
     "(1)."),
    ("### 7.10 ", "## 8. ", "At a base update no local pass counts,"),
    ("### 7.10 ", "## 8. ", "besides `base_moved` and the released "
     "`merge_hold`, which stays listed with the `flag` "
     "`--accept-merge-hold`, `merge_blockers` lists only CI entries."),
    ("### 7.10 ", "## 8. ", "in a temporary worktree so that no ignored "
     "local file is overwritten (§12.2 rule 3)"),
    ("### 7.10 ", "## 8. ", "with `git merge --ff-only --no-overwrite-ignore "
     "<full-sha>`, which refuses to overwrite a local file"),
    ("3. **Request a review", "4. **Asynchronous handoff",
     "it makes the merge in a temporary detached worktree, "
     "`<scratch_root>/issue-<N>/merge`, which holds no local files,"),
    ("3. **Request a review", "4. **Asynchronous handoff",
     "It removes a detached one that these steps left in a broken-off "
     "attempt with `--force`, before it makes a new one; anything else at "
     "that path it leaves, reports, and waits."),
    ("3. **Request a review", "4. **Asynchronous handoff",
     "`find <merge-dir> -mindepth 2 -name .git`, where `<merge-dir>` is the "
     "temporary worktree, must print nothing and exit 0, and no path that "
     "`git worktree list --porcelain` names may lie inside it."),
    ("3. **Request a review", "4. **Asynchronous handoff",
     "When a check finds something or fails, or the Implementer cannot "
     "tell, it removes nothing, reports the paths, and waits."),
    ("8. **Approval and merge [adapted]", "**Review before merge",
     "merges the fetched base branch in the way that rule 3 gives,"),
    ("### 7.10 ", "## 8. ", "so it can neither hide a moved base nor make a "
     "review valid."),
    ("### 7.10 ", "## 8. ", "which after a base update is the update and "
     "not the reviewed commit"),
    ("## 9. ", "## 10. ", "no approval carries over to a base update"),
    ("### 10.2 ", "### 10.3 ", "the keys `reviewed_head`, `base_updates`, "
     "and `not_carried` of `approval` (#250)"),
    ("### 10.2 ", "### 10.3 ", "the approval at a base update (#250),"),
    ("2. **Implementation workflow", "3. **Request a review",
     "and commit it; merge a moved base branch, as rule 3 says (#250); run "
     "the relevant tests, checks, and validation; push;"),
    ("3. **Request a review", "4. **Asynchronous handoff",
     "It does this once for each push:"),
    ("5. **Handling", "6. **Non-blocking", "after making changes, commit "
     "them, merge a moved base branch (rule 3, #250), run the relevant tests "
     "and validation, and push;"),
    ("8. **Approval and merge [adapted]", "**Review before merge",
     "**An approved branch with a moved base (#250).**"),
    ("8. **Approval and merge [adapted]", "**Review before merge",
     "`merge_blockers` lists nothing but `base_moved`, CI entries, and the "
     "released `merge_hold`, whose `flag` is `--accept-merge-hold`;"),
    ("## 14. ", "## 15. ", "| Approved branch updated on the forge (#250) |"),
    ("### 18.1 ", "### 18.2 ", "other than exactly the reviewed head or a "
     "base update of it"),
    ("### 18.1 ", "### 18.2 ", "unless the new head is a base update whose "
     "checks passed (#250)"),
    ("## 19. ", "## 20. ", "was only simulated,"),
)
DOCUMENTS = {
    "README.md": (
        "an approval never carries over when the base branch moves, because "
        "nothing would test the combined code.",
        "A local pass never counts at a base update,",
        "It counts only at the commit that was reviewed: once the "
        "Implementer has merged a moved base branch into an approved one, "
        "the checks on the forge have to pass.",
        "The one exception is a base update, a commit that only merges the "
        "moved base branch",
        "When Git's default text merge of the two has no conflict and the "
        "new head has exactly its content, the new head is a *base update*. "
        "Merge drivers, attributes, and settings change nothing about that:",
        "Your release of a hold and the approval count for it too, no review "
        "is used, and only the checks at the new head still have to pass, and "
        "a final run if one is needed and has not passed yet.",
        "when the merged one differs from it only by base updates, the "
        "report says so.",
    ),
    "docs/magi-squad-example.md": (
        "When the new head has exactly the content of Git's default text "
        "merge of the two, without a conflict and whatever merge drivers and "
        "attributes say, the approval carries over to the new head, and the "
        "merge waits only "
        "for the checks there;",
    ),
    "GLOSSARY.md": (
        "**Base update**: A head that only merges the moved base branch into "
        "an approved head, or into another base update of it, without a "
        "conflict in Git's text merge.",
    ),
    "AGENTS.md": (
        "Once CI has passed at the approved head, the run comes before that "
        "base update. When CI has not passed there, the update comes first, "
        "and the run follows at the updated head once CI has passed there.",
        "the approved head is a base update of a head where the run passed "
        "or was skipped:",
        "After a base update under that instruction it merges without a new "
        "“ready to merge”,",
        "**Before every push**, the Implementer runs `make check`,",
    ),
}


class BaseUpdateTextTests(unittest.TestCase):
    def test_the_skill_states_each_point_in_its_section(self) -> None:
        skill = packaged_skill("squad-implementer").decode()
        for title, rules in SKILL.items():
            text = flat(section(skill, f"\n## {title}\n", "\n## "))
            place = 0
            for rule in rules:
                with self.subTest(title=title, rule=rule[:60]):
                    self.assertEqual(text.count(rule), 1)
                    self.assertGreaterEqual(text.index(rule), place)
                    place = text.index(rule)

    def test_the_specification_states_the_rule_at_each_place(self) -> None:
        spec = (PROJECT_ROOT / "docs/magi-squad-spec.md").read_text()
        for start, end, rule in SPEC:
            with self.subTest(start=start, rule=rule[:60]):
                self.assertEqual(
                    flat(section(spec, "\n" + start, "\n" + end)).count(rule),
                    1)

    def test_the_other_documents_state_it(self) -> None:
        for name, rules in DOCUMENTS.items():
            text = flat((PROJECT_ROOT / name).read_text())
            for rule in rules:
                with self.subTest(name=name, rule=rule[:60]):
                    self.assertIn(rule, text)

    def test_no_document_keeps_the_old_rule(self) -> None:
        for name in ("docs/magi-squad-spec.md", *DOCUMENTS):
            text = flat((PROJECT_ROOT / name).read_text())
            for old in ("does not reuse an approval for the older head",
                        "pushes, and has the new head reviewed. When the "
                        "review budget is used up",
                        "obtain review of the new head"):
                with self.subTest(name=name, old=old):
                    self.assertNotIn(old, text)


if __name__ == "__main__":
    unittest.main()
