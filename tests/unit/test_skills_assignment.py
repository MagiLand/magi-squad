"""The assignment of an issue and the inbox in the skill and the documents
(#249)."""

import re
import unittest

from tests._support import PROJECT_ROOT, add_src_to_path, flat, section

add_src_to_path()

from magi_squad.herdr import FRESH_SESSION, start_line  # noqa: E402
from magi_squad.inbox import WAITS_FOR  # noqa: E402
from magi_squad.initialization import AgentKind  # noqa: E402
from magi_squad.skills import packaged_skill  # noqa: E402

# Word for word as the Task gives them. The fifth new paragraph, the one of
# section 1, stands in `NAME_PARAGRAPHS` of `test_skills.py`.
ASSIGN = (
    "Start an issue for another Implementer only when the Developer tells "
    "you to in this conversation and names both the issue and the "
    "Implementer. When one of the two is missing, ask. `magi-squad inbox` "
    "shows who is free. Write a body file in `<scratch_root>/issue-<N>` that "
    "quotes, word for word, what the Developer said about this issue and its "
    "merge, with every condition. Leave out what does not concern the issue, "
    "because the text is posted on it. Then run `magi-squad issue start --as "
    "implementer --issue <N> --branch <branch> --to <name> --merge approved "
    "--body <file>`. Pass `--merge developer` instead when the Developer "
    "kept the merge (for example “don't merge” or “I'll merge”) or tied it "
    "to a condition. One instruction can name several issues: run the "
    "command once for each. Pass `--accept-unfinished` only when the "
    "Developer says that this Implementer takes the issue in addition to an "
    "unfinished one.",
    "For such a start, the following holds in place of what the first "
    "paragraph of this section says about refusals and exit 3. On exit 0, "
    "report the issue, its new owner, and the branch to the Developer. The "
    "other Implementer owns the issue from then on: do no work on it, do not "
    "wait for it, and do not read its pane or send it anything. On exit 3, "
    "run the same command once more, unless the message says that the "
    "Implementer is not ready for input, says that the issue has another "
    "owner, or names `issue reassign`. In every other case, also after a "
    "failure of the forge with exit 1, and when the second run fails, report "
    "the message and wait. Do not try again on your own, and do not follow "
    "section 12 for this command. When the Developer says that the "
    "Implementer has not begun, run the same command again with the same "
    "body file. Keep that file until the issue has a pull request.",
)
INBOX = (
    "The line `issue=<N>` of section 1 resumes you as well. The handoff ends "
    "your work on that pull request, not on your other issues. While you own "
    "more than one unfinished issue, run `magi-squad inbox --implementer "
    "<your name> --json` at the moment when this skill would let you become "
    "idle. A wait for CI that section 3 or section 8 asks for, or for the end "
    "of a final run (section 8), is no such moment: finish it first. Go on "
    "with each entry whose `waits_for` is `implementer`, unless you wait "
    "there for the Developer's answer. The inbox only points to an issue: "
    "before you act on an entry, read `status` for its pull request, or "
    "`issue view` when it has none. On an entry with a pull request, go on as "
    "on “check the PR” (section 5). On an entry without one, go on with the "
    "issue. When you have not begun it, do as section 1 says for the line "
    "`issue=<N>`, and when `start` is null, do not begin it: ask the "
    "Developer whether you should, together with what section 1 asks after "
    "“Continue issue #N”, and wait for the answer. Then run the command "
    "again, and become idle as soon as it shows nothing that you can go on "
    "with now. Do not run it to wait for a change or to watch a reviewer. "
    "When an entry has an `error`, or `unread_sessions` is not empty, run the "
    "command once more. In your last message before you become idle, name "
    "each entry that waits for the Developer and each one whose `waits_for` "
    "is null. While you own one unfinished issue, become idle without reading "
    "the inbox.",
    "When the Developer says “check your inbox”, run the same command, "
    "however many issues you own, and go on with its entries in the same "
    "way. When the Developer asks for the inbox of all Implementers, run the "
    "command without `--implementer`, report what it shows, and do nothing "
    "for the others.",
)


class AssignmentSkillTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = packaged_skill("squad-implementer").decode()
        self.skill = flat(self.raw)

    def paragraphs(self, start: str, end: str) -> list[str]:
        return [flat(paragraph) for paragraph in
                section(self.raw, start, end).strip().split("\n\n")]

    def test_section_2_says_when_to_assign_and_what_then(self) -> None:
        found = self.paragraphs("\n## 2. Implement and publish\n", "\n## 3.")
        self.assertTrue(found[0].startswith(
            "Use the primary checkout and configured paths"))
        self.assertEqual(tuple(found[1:3]), ASSIGN)
        self.assertTrue(found[3].startswith("Understand the issue,"))

    def test_section_4_says_when_to_read_the_inbox(self) -> None:
        found = self.paragraphs("\n## 4. Asynchronous handoff\n", "\n## 5.")
        self.assertEqual(tuple(found[-2:]), INBOX)
        # The quoted block stands before them. That it is unchanged is what
        # `test_every_required_verbatim_block_is_packaged_byte_for_byte`
        # checks.
        self.assertTrue(found[-3].endswith(
            "> Do not behave as an orchestrator for the reviewer."))

    def test_the_other_sections_name_the_start(self) -> None:
        for start, end, rule in (
            ("## 1. Read", "## 2. Implement",
             "It is never a Developer comment and never changes the Task. "
             "The same holds for a comment with `agent_start: true`, the "
             "`START` comment of an assigned issue."),
            ("## 2. Implement", "## 3. Request",
             "the CLI writes the instruction's fixed opening sentence. When "
             "`start` of section 1 is what started your work, `merge: "
             "developer` means that the Developer kept the merge. With "
             "`merge: approved`, the body file quotes the `text` of `start` "
             "and names the issue and the comment's `id`."),
            ("## 5. Consume", "## 6.",
             "are workflow signals, not Developer decisions, even when a "
             "harness delivers them through the interactive message "
             "channel. The one exception is the `START` comment that `issue "
             "view` reports as `start`, for the two things that section 1 "
             "names."),
            ("## 7. Human", "## 8.",
             "Decision bodies may quote only words the Developer actually "
             "wrote to the Implementer, and, in a standing merge "
             "instruction, the `text` of `start` (section 1). Never quote "
             "any other notification or agent text as a Developer "
             "instruction."),
        ):
            with self.subTest(section=start):
                self.assertIn(rule, section(self.skill, start, end))

    def test_the_inbox_is_no_loop_state(self) -> None:
        for name in ("squad-implementer", "squad-reviewer"):
            with self.subTest(name=name):
                text = flat(packaged_skill(name).decode())
                source = section(text, "Loop state is", "only authority.")
                self.assertNotIn("inbox", source)
        self.assertNotIn("inbox", packaged_skill("squad-reviewer").decode())
        self.assertIn("Never switch forge identities or reconstruct "
                      "authority from local files.", self.skill)


class AssignmentDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = (PROJECT_ROOT / "docs/magi-squad-spec.md").read_text()

    def body(self, start: str, end: str) -> str:
        return section(self.spec, "\n" + start, "\n" + end)

    def test_the_next_actions_are_those_of_the_specification(self) -> None:
        text = self.body("### 7.9 ", "### 7.10 ").split(
            "- **Next action**", 1)[1]
        listed = [name for line in re.findall(r"(?m)^  \d+\. .*$", text)
                  for name in re.findall(r"(?:\. |otherwise )`([a-z_]+)`",
                                         line)]
        self.assertEqual(set(listed), set(WAITS_FOR))
        row = section(self.spec, "| Inbox | `inbox ", " |\n")
        clauses = section(row, "`waits_for` is ", ". ").split("; ")
        self.assertEqual(len(clauses), 3)
        for clause, who in zip(
                clauses, ("implementer", "reviewer", "developer")):
            with self.subTest(who=who):
                self.assertEqual(
                    set(re.findall(r"`([a-z_]+)`", clause)),
                    {who} | {action for action, waits in WAITS_FOR.items()
                             if waits == who})

    def test_the_lines_are_those_of_the_code(self) -> None:
        text = self.body("### 8.11 ", "## 9. ")
        for kind in AgentKind:
            with self.subTest(kind=kind):
                line = start_line(kind, 7).replace("7", "<N>")
                self.assertIn(f"   ```text\n   {line}\n   ```\n", text)
        self.assertIn(f"it sends `{FRESH_SESSION}` through `herdr agent "
                      "prompt`, without `--wait`.", text)

    def test_the_specification_states_the_rules(self) -> None:
        for start, end, parts in (
            ("### 3.3 ", "### 3.4 ", (
                "`inbox` reads the agents of every running session too, and "
                "it also works when no session or more than one holds "
                "Implementers (#249).",
            )),
            ("### 3.4 ", "### 3.5 ", (
                "| Assignment | One agent starts an issue for an "
                "Implementer, which the Developer named or the Coordinator "
                "chose, with `issue start --to <name> --merge <value> "
                "--body <file>`.",
                "| Inbox | What the unfinished issues of an Implementer wait "
                "for,",
            )),
            ("### 4.1 ", "### 4.2 ", (
                "- can tell one Implementer to start an issue for another "
                "one, naming both the issue and the Implementer, and says "
                "with it whether the merge is allowed (§8.11, #249); can say "
                "“check your inbox” to an Implementer,",
            )),
            ("### 4.2 ", "### 4.3 ", (
                "- creates the issue worktree with `issue start`, unless "
                "another agent started the issue for it,",
                "- starts an issue for another Implementer only on the "
                "Developer's explicit instruction, and does no work on that "
                "issue afterwards",
                "- begins an issue that another agent started for it on the "
                "line `issue=<N>`, when `issue view` reports it as the owner "
                "and a `start`",
                "- reads its inbox before it becomes idle while it owns more "
                "than one unfinished issue, and when the Developer says "
                "“check your inbox”",
            )),
            ("### 5.2 ", "### 5.3 ", (
                "The one exception is `start_comment` in an implementation "
                "ownership record, the ID of a `START` comment (below, #249).",
                "The record of an assigned issue also has `start_comment` "
                "(#249): the ID of the `START` comment that counts for the "
                "issue (§7.1), or `null` until that comment is posted.",
                "where version 2 may have `start_comment`, `null` or a "
                "positive integer, or leave it out (#249),",
                "an assignment changes only the field `start_comment`, under "
                "the lock, while the worktree is still the one of its start "
                "and the owner is still the one that it wrote (#249). It "
                "knows the worktree by the file `commondir` in its Git "
                "directory, which Git writes once, when it adds the "
                "worktree; so a worktree that has taken the place of a "
                "removed one is another start, also with the same owner and "
                "the same branch. `pr create` keeps that field. `issue "
                "reassign` removes it when it changes the owner,",
            )),
            ("### 7.1 ", "### 7.2 ", (
                "An `EXTENDED` line also counts only from the Implementer "
                "identity (#241). So does a `START` line (#249).",
                "the `LOCAL_CI` line, the `FINAL_RUN` line, the `START` line,",
                "`budget extend`, and `issue start` refuse a body",
                "AGENT_SQUAD/0.5.0 START implementer=<name> "
                "merge=<approved|developer>\n",
                "a login in `developer_accounts` does not make it count. "
                "Which valid `START` counts for an issue is said by "
                "`start_comment` in the ownership record (§5.2), and it must "
                "name the owner.",
                "with one exception: while the record holds `null`, a second "
                "run of `issue start` takes the newest one for the same "
                "Implementer when it has the same `merge` and the same text, "
                "also when it was posted for an earlier start (§8.11).",
                "On a pull request it is a misplaced line: `status` reports "
                "it as a diagnostic and ignores it.",
            )),
            ("### 7.2 ", "### 7.3 ", (
                "A `START` comment (§7.1) is no later Developer comment "
                "(#249).",
            )),
            ("### 7.6 ", "### 7.7 ", (
                "the quote comes from the `START` comment that counts, and "
                "names the issue and the comment's ID; `merge=developer` in "
                "its line means that the Developer kept the merge (§7.1, "
                "#249).",
            )),
            ("### 8.2 ", "### 8.3 ", (
                "The exceptions are the calls of #254, of `inbox` (#249), "
                "and of the two `coordinator` commands (#243) that §3.3 "
                "names,",
                "`doctor --live-reviewer`, and an assignment (§8.11, #249) "
                "fail when no session or more than one matches,",
            )),
            ("### 8.4 ", "### 8.5 ", (
                "The `/clear` of an assignment (§8.11) is text that goes "
                "through `agent prompt` like every other line, and it never "
                "answers a prompt (#249).",
            )),
            ("### 8.7 ", "### 8.8 ", (
                "`inbox` finds such an issue: it shows what each unfinished "
                "issue waits for, and at which Implementer's pane somebody "
                "should look (§10.2, #249). No marker, outbox, or retry "
                "queue exists.",
            )),
            ("### 8.8 ", "### 8.9 ", (
                "While it owns more than one unfinished issue, it runs `inbox "
                "--implementer <its name> --json` at the moment when the "
                "skill would let it become idle; a wait for CI or for the end "
                "of a final run (#273) is no such moment.",
                "when it has not begun that issue, it does what §12.2 rule 1 "
                "says for the line `issue=<N>`, and when `start` is null, it "
                "does not begin the issue: it asks the Developer whether it "
                "should,",
                "It never runs the command to wait for a change or to watch "
                "a Reviewer.",
                "An Implementer that owns one unfinished issue becomes idle "
                "without reading the inbox. When the Developer says “check "
                "your inbox”, it does the same, however many issues it owns;",
            )),
            ("### 8.11 ", "## 9. ", (
                "Herdr reports `idle` or `done` for its agent. `working`, "
                "`blocked`, and `unknown` are not ready,",
                "it reads the assigned Implementer's state again, and goes "
                "on only when Herdr answers with that Implementer's name and "
                "it is ready for input.",
                "It leaves this out when that Implementer owns another "
                "unfinished issue,",
                "The comment is on the forge before any line is sent, so the "
                "line carries no authority,",
                "the command exits 3. The issue has started; the message "
                "says so, says what failed, and gives the same command,",
                "So the newest valid `START` on the issue with the same name "
                "decides, by its time and then its ID: when it has the same "
                "`--merge` and the same text, the command takes it, and when "
                "there is none, the command posts one; it writes the ID into "
                "the record. In both cases a comment that differs ends the "
                "command with exit 1, which changes nothing and names the "
                "comment, so a second run cannot turn a kept merge into an "
                "allowed one.",
                "The command sends the line again, and never `/clear`, "
                "because the Implementer may have begun already.",
                "the first line that Herdr sent after `/new` was lost with "
                "Codex in 11 of 11 rounds,",
                "So nobody leaves unsent text in the pane of an Implementer.",
            )),
            ("### 10.1 ", "### 10.2 ", (
                "The one exception is `start_comment` in an ownership record "
                "(§5.2). It holds only the ID of a comment. The Developer's "
                "words and the permission to merge stand on the forge.",
                "`issue start` writes to it only in an assignment, which "
                "posts the `START` comment (§8.11, #249).",
                "an assignment that has started the issue and could not "
                "finish the start (§8.11, #249),",
                "an assignment refused because the Implementer is not ready "
                "for input (§8.11, #249),",
            )),
            ("### 10.2 ", "### 10.3 ", (
                "`agent_start`, true exactly for a valid `START` (§7.1, "
                "#249),",
                "`start` (#249), the valid `START` comment whose ID the "
                "issue's record holds and which names the owner,",
                "`own_unfinished` (#249), the list of the unfinished issues "
                "that it owns,",
                "Without `--merge` and `--body` it writes nothing to the "
                "forge.",
                "An assignment also prints `assignment`, with `merge`, "
                "`comment` (the ID of the `START` comment), `posted` "
                "(whether this run posted it), and `cleared` (whether this "
                "run sent `/clear`);",
                "Another combination of `--to`, `--merge`, and `--body` is a "
                "usage error (exit 2).",
                "and removes `start_comment` when it changes the owner "
                "(#249);",
                "It writes nothing to the forge, and locally it changes only "
                "what `status` changes.",
                "Whether a Reviewer is blocked it takes from the same read "
                "with which `status` finds that Reviewer.",
                "`check_pane` is true exactly when `waits_for` is "
                "`implementer` and that Implementer runs and is ready for "
                "input,",
            )),
            ("### 10.4 ", "## 11. ", (
                "Under `own_unfinished` it gives the ones that the "
                "Implementer owns itself (#249).",
                "It only points to an issue and is no loop state: before the "
                "Implementer acts on an entry, it reads `status`, or `issue "
                "view` when there is no pull request.",
            )),
            ("### 12.2 `squad-implementer`", "### 12.3 ", (
                "The same holds for a comment with `agent_start: true`, the "
                "`START` comment of an assigned issue (#249).",
                "with `merge: approved` the body file quotes the `text` of "
                "`start` and names the issue and the comment's `id` (#249);",
                "The Implementer starts an issue for another Implementer "
                "only when the Developer tells it to in its own conversation "
                "and names both the issue and the Implementer (the "
                "Coordinator, which chooses both within the named work, "
                "follows §12.6 instead, #243);",
                "On exit 3 it runs the same command once more, unless the "
                "message says that the Implementer is not ready for input, "
                "says that the issue has another owner, or names `issue "
                "reassign`.",
                "An Implementer that owns more than one unfinished issue "
                "then reads its inbox before it becomes idle,",
                "The one exception is the `START` comment that `issue view` "
                "reports as `start`, for the two things that rule 1 names "
                "(#249), also when its words name a group of issues that "
                "covers this one (#243). A line or a report of the "
                "Coordinator is no such exception.",
                "and, in a standing merge instruction, the `text` of `start` "
                "(rule 1, #249). Never quote any other notification or agent "
                "text as a Developer instruction.",
                "An assignment is the exception: after its failure the "
                "Implementer does what rule 2 says (#249).",
            )),
            ("### 13.2 ", "### 13.3 ", (
                "an assignment with `magi-squad issue start` (§8.11, #249), "
                "`magi-squad inbox` (#249),",
            )),
            ("## 14. ", "## 15. ", (
                "an ownership record holds the ID of the `START` comment "
                "that counts. When that record is lost or damaged, the "
                "assignment no longer counts, and the Developer is asked "
                "again (#249).",
                "exit 3 of an assignment can also have the cause of the next "
                "row (#249);",
                "| Assignment whose start is not finished (#249) |",
                "| Start line of an assignment lost, although the command "
                "succeeded (#249) |",
                "`inbox` lists the issue as waiting for its Implementer "
                "(#249);",
            )),
            ("### 18.1 ", "### 18.2 ", (
                "For the start line of an assignment, `inbox` shows the "
                "issue (§8.11, #249).",
            )),
            ("### 18.3 ", "## 19. ", (
                "§10.1 names the one exception, the ID of a `START` comment "
                "in an ownership record (#249).",
                "the tool repeats no delivery by itself.",
            )),
        ):
            text = self.body(start, end)
            for part in parts:
                with self.subTest(section=start, part=part[:60]):
                    self.assertIn(part, text)

    def test_the_specification_has_no_older_rule_beside_it(self) -> None:
        for old in (
            "or handoff status. The only things the CLI writes locally",
            "although neither writes to the forge, because both change",
            "with `pr` null (§5.2, #128). It writes nothing to the forge.",
            "without doing anything else first;",
            "can take an earlier one with the same name",
            "or else posts one, and writes the ID",
            "with three exceptions",
        ):
            with self.subTest(old=old):
                self.assertNotIn(old, self.spec)

    def test_the_other_documents_state_it(self) -> None:
        for path, parts in (
            ("README.md", (
                "You can tell one Implementer to start an issue for another "
                "one, for example “Let `implementer-bravo` start issue #42”. "
                "Name both the issue and the Implementer; `magi-squad inbox` "
                "shows who is free.",
                "The command posts it on the issue in a `START` comment, so "
                "your words are public wherever the issue is.",
                "`--merge developer` says that you kept the merge or tied it "
                "to a condition.",
                "The command ends that Implementer's conversation with "
                "`/clear` and then sends it one line, on which it begins. It "
                "leaves `/clear` out while the Implementer owns another "
                "unfinished issue.",
                "The other Implementer must run, and Herdr must show it as "
                "`idle` or `done`.",
                "When the message says that the Implementer is not ready for "
                "input, wait until it is `idle` or `done` first. When the "
                "message says that the issue has another owner, or names "
                "`issue reassign`, do not run the command again.",
                "The comment that `issue start` posts on an issue for "
                "another Implementer begins with `AGENT_SQUAD/0.5.0 START`; "
                "it counts only for that issue's owner, and only for the "
                "start and the merge.",
                "`magi-squad inbox` shows what every unfinished issue waits "
                "for: its Implementer, the Reviewer, or you.",
                "or an issue that was started for another Implementer "
                "without reaching it |",
                "or a start for an Implementer that is not ready for input,",
                "| `inbox` | Show what the unfinished issues of each "
                "Implementer wait for, and which Implementer is free;",
            )),
            ("GLOSSARY.md", (
                "**Assignment**: One agent starts an issue for an "
                "Implementer that the Developer named, or that the "
                "Coordinator chose. The Developer's words go into a comment "
                "on the issue, the `START` comment, and the assigned "
                "Implementer becomes the owner and begins the issue on one "
                "line in its pane.",
                "**Inbox**: What the unfinished issues of an Implementer "
                "wait for: the Implementer itself, the Reviewer, or the "
                "Developer. Magi Squad derives it each time from the "
                "ownership records, the pull requests, and Herdr, and stores "
                "nothing. It only points to an issue and is no loop state.",
            )),
        ):
            text = flat((PROJECT_ROOT / path).read_text())
            for part in parts:
                with self.subTest(path=path, part=part[:60]):
                    self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
