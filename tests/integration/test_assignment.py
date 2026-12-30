"""One agent starts an issue for another Implementer (#249)."""

from collections.abc import Callable, Iterator
import contextlib
from dataclasses import replace
import json
import shlex
import sys
import unittest
from unittest.mock import patch

from magi_squad.conventions import TAG
from magi_squad.forge import ForgeError
from magi_squad.forgejo import Forgejo
from magi_squad.github import GitHub
from magi_squad.herdr import HerdrClient

from tests.forge_support import ForgeFixture, ForgejoFixture, is_write
from tests.integration.test_implementers import (
    ALFA, BRAVO, Fixture, PREFIX,
)

CHARLIE, DELTA = f"{PREFIX}-charlie", f"{PREFIX}-delta"
WORDS = "The Developer said:\n\n> Let's start on issue #1 with alfa."
CLEAR = "/clear"
AGAIN = "; the same command run again finishes it: magi-squad issue start"


def line(issue: int) -> str:
    return f"$squad-implementer issue={issue}"


class AssignmentFixture(Fixture):
    adapter: type = GitHub

    def setUp(self) -> None:
        super().setUp()
        self.ready(ALFA, BRAVO)

    def ready(self, *names: str, status: str = "idle",
              **values: object) -> None:
        self.f.herdr_settings(implementers=[
            self.agent(name, status=status, **values) for name in names])

    def options(self, name: str = ALFA, merge: str = "approved",
                words: str = WORDS) -> tuple[str, ...]:
        return ("--to", name, "--merge", merge, "--body",
                self.f.write("words.md", words))

    def assign(self, issue: int = 1, name: str = ALFA, *more: str,
               merge: str = "approved", words: str = WORDS,
               **values: object) -> dict:
        return self.start(
            issue, *self.options(name, merge, words), *more, **values)

    def comments(self, issue: int) -> list[dict]:
        return self.f.read_model()["issues"][str(issue)]["conversation"]

    def view(self, issue: int = 1) -> dict:
        return self.f.cli(
            "issue", "view", "--issue", str(issue), cwd=self.f.repo)

    def say(self, issue: int, body: str, login: str = "developer") -> int:
        """Put a comment on the issue that no command posted."""
        model = self.f.read_model()
        model["next_id"] += 1
        ident = model["next_id"]
        model["issues"][str(issue)]["conversation"].append({
            "id": ident, "body": body, "user": {"login": login},
            "created_at": "2026-01-02T00:00:00Z",
            "updated_at": "2026-01-02T00:00:00Z"})
        self.f.save_model(model)
        return ident

    def unchanged(self, run: Callable[[], dict], *says: str) -> None:
        """A refusal that leaves everything as it was."""
        before = self.everything(), self.f.read_model()["issues"]
        error = run()["error"]
        for text in says:
            self.assertIn(text, error)
        self.assertEqual(
            (self.everything(), self.f.read_model()["issues"]), before)

    @contextlib.contextmanager
    def after_the_comment(self, act: Callable[[], object]) -> Iterator[None]:
        """Let something happen between the forge's write and its answer."""
        real = self.adapter.comment

        def comment(forge: object, number: int, body: str) -> object:
            posted = real(forge, number, body)
            act()
            return posted

        with patch.object(self.adapter, "comment", comment):
            yield


class AssignmentContract(AssignmentFixture):
    """What holds on both forges."""

    def test_an_assignment(self) -> None:
        f = self.f
        base = f.git("rev-parse", "origin/main")
        self.ready(ALFA)
        self.f.herdr_settings(implementers=[
            self.agent(ALFA, status="idle"), self.agent(BRAVO, status="done"),
        ])
        for issue, name, merge, unfinished in (
            (1, ALFA, "approved", []), (2, BRAVO, "developer", []),
            (3, ALFA, "approved", [1]),
        ):
            with self.subTest(issue=issue):
                calls, writes = len(self.herdr_calls()), len(self.writes())
                result = self.assign(
                    issue, name, *(("--accept-unfinished",) if unfinished
                                   else ()), merge=merge)
                comment, = self.comments(issue)
                self.assertEqual(comment["body"], (
                    f"{TAG} START implementer={name} merge={merge}\n\n"
                    f"{WORDS}"))
                self.assertEqual(comment["user"]["login"], "developer")
                self.assertEqual(result, {
                    "issue": issue, "implementer": name,
                    "branch": f"issue-{issue}",
                    "worktree": str(self.root / f"issue-{issue}"),
                    "base": base, "accepted_unfinished": [
                        {"issue": n, "pr": None,
                         "worktree": str(self.root / f"issue-{n}")}
                        for n in unfinished],
                    "blockers_shown": True,
                    "assignment": {
                        "merge": merge, "comment": comment["id"],
                        "posted": True, "cleared": not unfinished},
                })
                self.assertEqual(self.read(issue), {
                    "schema_version": 2,
                    "path": str(self.root / f"issue-{issue}"),
                    "common": str(f.repo / ".git"),
                    "branch": f"issue-{issue}", "issue": issue, "pr": None,
                    "implementer": name, "start_comment": comment["id"]})
                self.assertEqual(f.git(
                    "rev-parse", "HEAD", cwd=self.root / f"issue-{issue}"),
                    base)
                # One prompt each, and no --wait.
                self.assertEqual(self.prompts(calls), [
                    *([] if unfinished else [[name, CLEAR]]),
                    [name, line(issue)]])
                self.assertEqual(len(self.writes()), writes + 1)
                view = self.view(issue)
                self.assertEqual(view["implementer"], name)
                self.assertEqual(view["start"], {
                    "id": comment["id"], "author": "developer",
                    "created_at": view["comments"][0]["created_at"],
                    "implementer": name, "merge": merge, "text": WORDS,
                    "branch": f"issue-{issue}",
                    "worktree": str(self.root / f"issue-{issue}"),
                    "pr": None})
                self.assertIs(view["comments"][0]["agent_start"], True)
                self.assertIs(view["comments"][0]["agent_note"], False)

    def test_a_failed_step_is_finished_by_the_same_command(self) -> None:
        f = self.f
        names = (ALFA, BRAVO, CHARLIE, DELTA)
        self.ready(*names)
        call = self.comment_call(1)
        for issue, name, faulty, mended, says, posted, prompts in (
            (1, ALFA, {"forge": {call: self.forge_fault}},
             {"forge": {}}, "posting the START comment failed: ", False, ()),
            (2, BRAVO, {"read_states": {BRAVO: "working"}},
             {"read_states": {}}, "the second look at the Implementer"
             f" failed: Implementer {BRAVO!r} is not ready for input: its"
             " agent in the Herdr session fixture is working", True, ()),
            (3, CHARLIE, {"refused_lines": [CLEAR]}, {"refused_lines": []},
             "sending /clear failed: herdr agent prompt failed", True,
             (CLEAR,)),
            (4, DELTA, {"refused_lines": [line(4)]}, {"refused_lines": []},
             "sending the start line failed: herdr agent prompt failed",
             True, (CLEAR, line(4))),
        ):
            with self.subTest(issue=issue):
                self.inject(faulty)
                calls = len(self.herdr_calls())
                error = self.assign(issue, name, expected=3)["error"]
                self.assertTrue(error.startswith(
                    f"error: issue #{issue} has started for {name!r} in"
                    f" {self.root / f'issue-{issue}'}, but the start is not"
                    " finished: "), error)
                self.assertIn(says, error)
                self.assertTrue(error.endswith(
                    f"{AGAIN} --as implementer --issue {issue} --branch"
                    f" issue-{issue} --to {name} --merge approved --body"
                    f" {f.root / 'words.md'}"), error)
                self.assertEqual(
                    [c["id"] for c in self.comments(issue)],
                    [self.read(issue)["start_comment"]] if posted else [])
                # Each one that was tried, also the one that failed: none
                # before the second look (REV-4 of PR #277).
                self.assertEqual(
                    self.prompts(calls), [[name, text] for text in prompts])
                self.inject(mended)
                calls = len(self.herdr_calls())
                result = self.assign(issue, name)
                comment, = self.comments(issue)
                self.assertEqual(
                    (result["base"], result["blockers_shown"],
                     result["assignment"]),
                    (None, None, {
                        "merge": "approved", "comment": comment["id"],
                        "posted": not posted, "cleared": False}))
                self.assertEqual(
                    self.read(issue)["start_comment"], comment["id"])
                self.assertEqual(self.prompts(calls), [[name, line(issue)]])
                self.assertEqual(
                    self.view(issue)["start"]["id"], comment["id"])

    def inject(self, faults: dict) -> None:
        faults = dict(faults)
        if "forge" in faults:
            self.f.settings(call_failures=faults.pop("forge"))
        self.f.herdr_settings(**faults)

    def lose_the_answer(self, issue: int, *options: str,
                        branch: str | None = None) -> dict:
        """Run an assignment whose comment lands without an answer."""
        def lose() -> None:
            raise ForgeError("the answer was lost")

        with self.after_the_comment(lose):
            error = self.here(
                "issue", "start", "--as", "implementer", "--issue",
                str(issue), "--branch", branch or f"issue-{issue}", *options,
                expected=3)["error"]
        self.assertIn(
            "posting the START comment failed: the answer was lost", error)
        self.assertIsNone(self.read(issue)["start_comment"])
        self.assertIsNone(self.view(issue)["start"])
        return self.comments(issue)[-1]

    def test_a_comment_whose_answer_was_lost(self) -> None:
        """The newest START for this Implementer decides (REV-1 of PR
        #277): a second run cannot replace a kept merge."""
        comment = self.lose_the_answer(1, *self.options(merge="developer"))
        # One for another Implementer, one by another account, and a line
        # of another form do not matter, although they are newer.
        for body, login in (
            (comment["body"].replace(ALFA, BRAVO), "developer"),
            (comment["body"].replace("developer", "approved"), "reviewer"),
            (comment["body"].replace("merge=developer", "merge=yes"),
             "developer"),
        ):
            self.say(1, body, login)
        for values in (
            {"merge": "approved"}, {"merge": "approved", "words": "Go."},
            {"merge": "developer", "words": WORDS + " Go."},
        ):
            with self.subTest(values=values):
                calls = len(self.herdr_calls())
                self.unchanged(
                    lambda: self.assign(expected=1, **values),
                    f"its START comment {comment['id']} does not hold the"
                    " same words and the same --merge; nothing was changed",
                    f"the Developer tells {ALFA!r} in its own pane to go on")
                self.assertEqual(self.prompts(calls), [])
        result = self.assign(merge="developer")
        self.assertEqual(result["assignment"], {
            "merge": "developer", "comment": comment["id"], "posted": False,
            "cleared": False})
        self.assertEqual(self.read(1)["start_comment"], comment["id"])
        self.assertEqual(self.view()["start"]["merge"], "developer")
        self.assertEqual(len(self.comments(1)), 4)

    def test_a_comment_that_did_not_land(self) -> None:
        fault = {"forge": {self.comment_call(1): self.forge_fault}}
        # Nothing has been said yet, so the second run says its own words.
        self.inject(fault)
        self.assign(expected=3)
        self.inject({"forge": {}})
        result = self.assign(merge="developer", words="Wait.")
        first = result["assignment"]["comment"]
        self.assertIs(result["assignment"]["posted"], True)
        self.assertEqual(self.view()["start"]["text"], "Wait.")
        # The issue is given up and assigned again with other words, and
        # that START does not land either.
        self.f.git("worktree", "remove", str(self.root / "issue-1"))
        self.inject(fault)
        self.assign(branch="again", expected=3)
        self.inject({"forge": {}})
        self.unchanged(
            lambda: self.assign(branch="again", expected=1),
            f"its START comment {first} does not hold the same words",
            "when that comment belongs to an earlier start of the issue")
        # One with the words of the earlier start takes its comment.
        result = self.assign(
            branch="again", merge="developer", words="Wait.")
        self.assertEqual(result["assignment"], {
            "merge": "developer", "comment": first, "posted": False,
            "cleared": False})

    def test_an_older_start_does_not_help_a_changed_run(self) -> None:
        self.assign()
        self.f.git("worktree", "remove", str(self.root / "issue-1"))
        kept = self.lose_the_answer(
            1, *self.options(merge="developer"), branch="again")
        # The first START of the issue allowed the merge with these words.
        self.unchanged(
            lambda: self.assign(branch="again", expected=1),
            f"its START comment {kept['id']} does not hold")
        result = self.assign(branch="again", merge="developer")
        self.assertEqual(result["assignment"]["comment"], kept["id"])

    def start_again(self, issue: int, name: str, branch: str | None) -> None:
        """Give the issue up and assign it once more, with a kept merge and
        a START that does not land."""
        self.f.git("worktree", "remove", str(self.root / f"issue-{issue}"))
        if branch is None:
            self.f.git("branch", "-D", f"issue-{issue}")
        self.inject(
            {"forge": {self.comment_call(issue): self.forge_fault}})
        self.assign(
            issue, name, branch=branch, merge="developer", expected=3)
        self.inject({"forge": {}})

    def test_the_issue_starts_again_while_the_comments_are_read(self) -> None:
        """A second run does not bind the START that it read to the
        worktree that has taken its place since."""
        comment = self.lose_the_answer(1, *self.options())
        real, calls = self.adapter.issue, len(self.herdr_calls())

        def issue(forge: object, number: int) -> dict:
            found = real(forge, number)
            self.start_again(1, ALFA, None)
            return found

        with patch.object(self.adapter, "issue", issue):
            error = self.here(
                "issue", "start", "--as", "implementer", "--issue", "1",
                "--branch", "issue-1", *self.options(), expected=3)["error"]
        self.assertIn(
            "issue #1 was given up and started again meanwhile; the posted"
            f" START comment {comment['id']} does not count", error)
        self.assertEqual(self.prompts(calls), [])
        self.assertIsNone(self.read(1)["start_comment"])
        self.assertIsNone(self.view()["start"])

    def test_the_issue_starts_again_while_the_comment_is_posted(self) -> None:
        """REV-2 of PR #277: the permission of the earlier start does not
        go to the worktree that takes its place."""
        for issue, name, branch in ((1, ALFA, "again"), (2, BRAVO, None)):
            with self.subTest(branch=branch):
                calls = len(self.herdr_calls())
                with self.after_the_comment(
                    lambda: self.start_again(issue, name, branch)
                ):
                    error = self.here(
                        "issue", "start", "--as", "implementer", "--issue",
                        str(issue), "--branch", f"issue-{issue}",
                        *self.options(name), expected=3)["error"]
                comment, = self.comments(issue)
                self.assertEqual(error, (
                    f"error: issue #{issue} was given up and started again"
                    f" meanwhile; the posted START comment {comment['id']}"
                    " does not count, and the new start was left as it is:"
                    " only issue reassign changes its owner"))
                self.assertEqual(self.prompts(calls), [])
                owner = self.read(issue)
                self.assertEqual(
                    (owner["implementer"], owner["branch"],
                     owner["start_comment"]),
                    (name, branch or f"issue-{issue}", None))
                self.assertIsNone(self.view(issue)["start"])

    def test_the_owner_changes_while_the_comment_is_posted(self) -> None:
        for issue, names in ((1, (BRAVO,)), (2, (BRAVO, ALFA))):
            with self.subTest(names=names):
                calls = len(self.herdr_calls())
                with self.after_the_comment(
                    lambda: [self.reassign(issue, name) for name in names]
                ):
                    error = self.here(
                        "issue", "start", "--as", "implementer", "--issue",
                        str(issue), "--branch", f"issue-{issue}",
                        *self.options(), expected=3)["error"]
                comment, = self.comments(issue)
                self.assertEqual(error, (
                    f"error: issue #{issue} has started, but it has another"
                    " owner now: issue reassign changed the owner meanwhile,"
                    f" and it is {names[-1]!r}; the posted START comment"
                    f" {comment['id']} does not count"))
                self.assertEqual(self.prompts(calls), [])
                owner = self.read(issue)
                self.assertEqual(owner["implementer"], names[-1])
                self.assertNotIn("start_comment", owner)
                self.assertIsNone(self.view(issue)["start"])
                self.unchanged(
                    lambda: self.assign(issue, names[-1], expected=1),
                    f"issue #{issue} has started")

    def test_the_whole_loop_with_the_field(self) -> None:
        """Issue 2 becomes PR 1, because the fake forges keep the comments
        of an issue and a pull request with one number together."""
        f = self.f
        start = self.assign(2)["assignment"]["comment"]
        head = self.push(2)
        self.assertEqual(self.create(2)["number"], 1)
        self.assertEqual(
            (self.read(2)["pr"], self.read(2)["start_comment"]), (1, start))
        self.assertEqual(
            (self.view(2)["start"]["id"], self.view(2)["start"]["pr"]),
            (start, 1))
        self.unchanged(lambda: self.assign(2, expected=1),
                       "issue #2 has started")
        f.cli("pr", "report", "--as", "implementer", "--pr", "1", "--report",
              f.report, cwd=self.root / "issue-2")
        # A START on the pull request is a misplaced line and no more.
        before = f.status()
        f.worktree = self.root / "issue-2"
        model = f.read_model()
        model["prs"]["1"].setdefault("conversation", []).append({
            "id": 9000, "created_at": "2026-01-02T00:00:00Z",
            "updated_at": "2026-01-02T00:00:00Z",
            "user": {"login": "developer"},
            "body": f"{TAG} START implementer={ALFA} merge=approved\n\nGo."})
        f.save_model(model)
        after = f.status()
        found, = [d for d in after["diagnostics"]
                  if d not in before["diagnostics"]]
        self.assertIn("9000", str(found))
        self.assertEqual({**after, "diagnostics": before["diagnostics"]},
                         before)
        f.cli("reviewer", "launch", "--pr", "1", cwd=f.repo)
        self.assertEqual(f.status()["next_action"], "reviewer_live")
        f.review("approved", head=head)
        self.assertEqual(self.read(2)["start_comment"], start)
        f.herdr_settings(snapshot_failure=True)
        f.cli("pr", "merge", "--as", "implementer", "--pr", "1", expected=3,
              cwd=f.repo)
        f.herdr_settings(snapshot_failure=False)
        self.assertEqual(f.cli(
            "pr", "cleanup", "--as", "implementer", "--pr", "1",
            cwd=f.repo)["exit_code"], 0)
        self.assertFalse((self.root / "issue-2").exists())


class GitHubAssignmentTests(AssignmentContract, unittest.TestCase):
    forge_fault = "gh: HTTP 502"

    def comment_call(self, issue: int) -> str:
        return f"POST /repos/MagiLand/trial/issues/{issue}/comments"


class ForgejoAssignmentTests(AssignmentContract, unittest.TestCase):
    fixture = ForgejoFixture
    adapter = Forgejo
    forge_fault = "drop"

    def comment_call(self, issue: int) -> str:
        return f"POST /repos/MagiLand/trial/issues/{issue}/comments"


class RefusalTests(AssignmentFixture, unittest.TestCase):
    def test_an_implementer_that_cannot_take_a_line(self) -> None:
        f = self.f
        not_ready = f"Implementer {ALFA!r} is not ready for input: its agent"
        for label, settings, expected, says in (
            ("absent", {"implementers": [self.agent(BRAVO, status="idle")]},
             1, ALFA),
            ("another kind", {"implementers": [
                self.agent(ALFA, status="idle", kind="claude"),
                self.agent(BRAVO, status="idle")]}, 1, "the kind 'claude'"),
            ("starting", {"implementers": [
                self.agent(ALFA, kind=None),
                self.agent(BRAVO, status="idle")]}, 1, "still starting"),
            ("nobody", {"implementers": []}, 1, "error: "),
            *((status, {"implementers": [self.agent(ALFA, status=status)]},
               4, f"{not_ready} in the Herdr session fixture is {status}")
              for status in ("working", "blocked", "unknown")),
            ("no listing", {"session_list_failure": True}, 1,
             "no session listing"),
        ):
            with self.subTest(label):
                f.herdr_settings(session_list_failure=False)
                f.herdr_settings(**settings)
                self.unchanged(lambda: self.assign(expected=expected), says)
        f.herdr_settings(session_list_failure=False)
        self.ready(ALFA)
        f.herdr_session(
            "other", implementers=[self.agent(BRAVO, status="idle")])
        self.unchanged(lambda: self.assign(expected=1), "fixture", "other")

    def test_the_checks_of_today_come_first(self) -> None:
        f = self.f
        model = f.read_model()
        model["issues"]["2"]["state"] = "closed"
        model["issues"]["3"]["blocked_by"] = ["1"]
        for number, values in (
            (5, {"pull_request": {"url": "https://example.invalid/pulls/5"}}),
            (6, {}), (7, {}),
        ):
            model["issues"][str(number)] = {
                **model["issues"]["1"], "id": number, "number": number,
                **values}
        model["issues"]["6"]["number"] = 44
        f.save_model(model)
        f.git("branch", "local")
        f.git("push", "-q", "origin", "main:refs/heads/remote")
        self.start(4, "--to", BRAVO)
        (self.root / "issue-7").mkdir()
        self.running(ALFA, BRAVO)
        for issue, name, branch, expected, says in (
            (1, "three", None, 1, "is no Implementer name"),
            (2, ALFA, None, 1, "issue #2 is not open"),
            (3, ALFA, None, 4, "blocked by open issues"),
            (5, ALFA, None, 1, "#5 is a pull request"),
            (99, ALFA, None, 1, "404"),
            (6, ALFA, None, 1, "the forge answered with issue #44"),
            (7, ALFA, None, 1, "not a registered worktree"),
            (1, ALFA, "a..b", 1, "not a valid branch name"),
            (1, ALFA, "main", 1, "the base branch"),
            (1, ALFA, "local", 1, "the branch local exists already"),
            (1, ALFA, "remote", 1, "exists already on origin"),
            (1, BRAVO, None, 4, "owns unfinished issues: #4"),
            (1, ALFA, None, 4, "is not ready for input"),
        ):
            with self.subTest(says):
                self.unchanged(lambda: self.assign(
                    issue, name, branch=branch, expected=expected), says)

    def test_the_options_and_the_body_file(self) -> None:
        body = ("--body", self.f.write("words.md", WORDS))
        merge = ("--merge", "approved")
        for options in (
            merge, body, (*merge, *body), ("--to", ALFA, *merge),
            ("--to", ALFA, *body),
        ):
            with self.subTest(options=options):
                self.unchanged(
                    lambda: self.start(1, *options, expected=2),
                    "--merge and --body go together and require --to")
        self.unchanged(lambda: self.start(
            1, "--to", ALFA, "--merge", "yes", *body, expected=2),
            "invalid choice: 'yes'")
        calls = len(self.f.read_model()["calls"])
        for words, says in (
            ("", "must not be empty"), (" \n\t\n", "must not be empty"),
            (f"{TAG} START implementer={ALFA} merge=approved\n\nGo.",
             "issue start body must start with prose; the CLI writes the"
             " START line"),
            (f"\n**{TAG} NOTE", "must start with prose"),
        ):
            with self.subTest(words=words):
                self.unchanged(
                    lambda: self.assign(words=words, expected=1), says)
        self.assertEqual(len(self.f.read_model()["calls"]), calls)

    def test_an_answer_that_is_not_the_start(self) -> None:
        """REV-5 of PR #277."""
        real = GitHub.comment
        for issue, name, change in (
            (1, ALFA, lambda c: {"body": c.body.replace(
                "approved", "developer")}),
            (2, BRAVO, lambda c: {"body": ""}),
            (3, CHARLIE, lambda c: {"author": "reviewer"}),
        ):
            with self.subTest(issue=issue):
                self.ready(ALFA, BRAVO, CHARLIE)
                calls = len(self.herdr_calls())

                def comment(forge: object, number: int, body: str) -> object:
                    posted = real(forge, number, body)
                    return replace(posted, **change(posted))

                with patch.object(GitHub, "comment", comment):
                    error = self.here(
                        "issue", "start", "--as", "implementer", "--issue",
                        str(issue), "--branch", f"issue-{issue}",
                        *self.options(name), expected=3)["error"]
                posted, = self.comments(issue)
                self.assertIn(
                    "posting the START comment failed: the forge answered"
                    f" with a comment {posted['id']} that is not the START"
                    " that was sent", error)
                self.assertIsNone(self.read(issue)["start_comment"])
                self.assertEqual(self.prompts(calls), [])

    def test_the_second_look_finds_another_agent(self) -> None:
        """REV-6 of PR #277."""
        real = HerdrClient._get_agent
        for issue, name, other in ((1, ALFA, CHARLIE), (2, BRAVO, None)):
            with self.subTest(other=other):
                calls = len(self.herdr_calls())

                def get(client: HerdrClient, *args: str,
                        **values: str) -> dict:
                    return {**real(client, *args, **values), "name": other}

                with patch.object(HerdrClient, "_get_agent", get):
                    error = self.here(
                        "issue", "start", "--as", "implementer", "--issue",
                        str(issue), "--branch", f"issue-{issue}",
                        *self.options(name), expected=3)["error"]
                self.assertIn(
                    "the second look at the Implementer failed: Herdr"
                    f" returned Implementer name {other!r}, expected"
                    f" {name!r}", error)
                self.assertEqual(self.prompts(calls), [])

    def test_the_command_of_the_error_can_be_run(self) -> None:
        """Also when the file's name begins with a dash (REV-8 of PR #277).
        With a space in it, argparse would take the name apart as well."""
        (self.f.repo / "-it's.md").write_text(WORDS)
        self.f.herdr_settings(refused_lines=[line(1)])
        error = self.start(
            1, "--to", ALFA, "--merge", "approved", "--body=-it's.md",
            expected=3)["error"]
        self.f.herdr_settings(refused_lines=[])
        command = shlex.split(error.partition(" finishes it: ")[2])
        self.assertEqual(command[0], "magi-squad")
        result = self.f.cli(*command[1:], cwd=self.f.repo)
        self.assertIs(result["assignment"]["posted"], False)

    def test_another_command_does_not_finish_the_start(self) -> None:
        self.ready(ALFA, BRAVO, CHARLIE)
        first = self.assign()["assignment"]["comment"]
        for label, values, says in (
            ("other words", {"words": WORDS + " Go."},
             f"its START comment {first} does not hold the same words"),
            ("another merge", {"merge": "developer"},
             f"its START comment {first} does not hold the same words"),
            ("another name", {"name": BRAVO}, "issue #1 has started"),
            ("another branch", {"branch": "other"}, "issue #1 has started"),
        ):
            with self.subTest(label):
                self.unchanged(
                    lambda: self.assign(expected=1, **values), says)
        # White space at the ends and the line ends do not count.
        result = self.assign(
            words="\r\n" + WORDS.replace("\n", "\r\n") + "\r\n \r\n")
        self.assertEqual(result["assignment"]["comment"], first)
        # A comment that somebody has changed since.
        model = self.f.read_model()
        kept = model["issues"]["1"]["conversation"][0]["body"]
        model["issues"]["1"]["conversation"][0]["body"] = "Gone."
        self.f.save_model(model)
        self.unchanged(lambda: self.assign(expected=1), "the same words")
        model["issues"]["1"]["conversation"][0]["body"] = kept
        self.f.save_model(model)
        for name in (BRAVO, ALFA):
            self.reassign(1, name)
            self.unchanged(lambda: self.assign(name=name, expected=1),
                           "issue #1 has started")
        self.start(2, "--to", CHARLIE)
        self.unchanged(lambda: self.assign(2, CHARLIE, expected=1),
                       "issue #2 has started")

    def test_a_second_run_needs_an_implementer_that_is_ready(self) -> None:
        self.assign()
        for status, expected in (("working", 4), ("blocked", 4), (None, 1)):
            with self.subTest(status=status):
                if status is None:
                    self.ready(BRAVO)
                else:
                    self.ready(ALFA, status=status)
                self.unchanged(
                    lambda: self.assign(expected=expected),
                    f"issue #1 has started for {ALFA!r} already; ")

    def test_a_second_run_asks_for_no_blocker_and_no_unfinished_issue(
        self,
    ) -> None:
        self.assign()
        self.start(2, "--to", ALFA, "--accept-unfinished")
        model = self.f.read_model()
        model["issues"]["1"]["blocked_by"] = ["3"]
        self.f.save_model(model)
        self.assertEqual(self.assign()["accepted_unfinished"], [{
            "issue": 2, "pr": None, "worktree": str(self.root / "issue-2")}])

    def test_without_the_two_options_nothing_changes(self) -> None:
        """The calls of ``issue start`` at a828bcd, with and without
        ``--to``."""
        f = self.f
        reads = [
            f"/repos/MagiLand/trial/issues/{{}}{end}" for end in (
                "", "/comments?per_page=100&page=1",
                "/dependencies/blocking?per_page=100&page=1",
                "/dependencies/blocked_by?per_page=100&page=1")]
        self.called_by(BRAVO)
        for issue, options, herdr in (
            (1, ("--to", ALFA), []),
            (2, (), [["session", "list", "--json"], ["agent", "list"],
                     ["pane", "process-info", "--pane", "own"]]),
        ):
            with self.subTest(options=options):
                calls = len(self.herdr_calls())
                forge = len(f.read_model()["calls"])
                result = self.start(issue, *options)
                self.assertEqual(set(result), {
                    "issue", "implementer", "branch", "worktree", "base",
                    "accepted_unfinished", "blockers_shown"})
                self.assertNotIn("start_comment", self.read(issue))
                self.assertEqual(self.herdr_calls()[calls:], herdr)
                made = f.read_model()["calls"][forge:]
                self.assertEqual([c for c in made if is_write(c)], [])
                self.assertEqual(
                    [a for c in made for a in c["arguments"]
                     if a.startswith("/repos/")],
                    [read.format(issue) for read in reads])
                self.assertEqual(self.comments(issue), [])

    def test_the_line_for_claude_code(self) -> None:
        path = self.f.repo / ".agent-squad/config.json"
        path.write_text(path.read_text().replace(
            '"kind": "codex"', '"kind": "claude"', 1))
        self.ready(ALFA, kind="claude")
        calls = len(self.herdr_calls())
        self.assign()
        self.assertEqual(self.prompts(calls), [
            [ALFA, CLEAR], [ALFA, "/squad-implementer issue=1"]])

    def plain(self, *args: str) -> str:
        result = self.f.run(
            [sys.executable, "-m", self.f.package, *args])
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_the_plain_output(self) -> None:
        command = ("issue", "start", "--as", "implementer", "--issue", "1",
                   "--branch", "issue-1", *self.options())
        first = self.plain(*command)
        comment = self.read(1)["start_comment"]
        worktree = self.root / "issue-1"
        self.assertTrue(first.startswith(
            f"Issue #1 started for {ALFA} in {worktree}.\n"
            f"START comment {comment} with merge=approved was posted, /clear"
            " was sent, and the line that starts the issue was sent.\n{"),
            first)
        again = self.plain(*command)
        self.assertTrue(again.startswith(
            f"Issue #1 had started already for {ALFA} in {worktree}.\n"
            f"START comment {comment} with merge=approved was there already,"
            " /clear was not sent, and the line that starts the issue was"
            " sent.\n{"), again)
        self.assertIn(
            f"Comment {comment} by developer is the START of an assigned"
            " issue, not a Developer comment.\n",
            self.plain("issue", "view", "--issue", "1"))


class CountingStartTests(AssignmentFixture, unittest.TestCase):
    """Which ``START`` counts, and which record is valid."""

    def test_which_comment_is_a_start(self) -> None:
        path = self.f.repo / ".agent-squad/config.json"
        config = json.loads(path.read_text())
        config["developer_accounts"] = ["owner"]
        path.write_text(json.dumps(config))
        self.start(1, "--to", ALFA)
        head = f"{TAG} START implementer={ALFA} merge="
        rows = [
            (head + "approved\n\nGo.", "developer", True),
            (head + "developer\n\nGo.", "Developer", True),
            (head + "approved\n\nGo.", "reviewer", False),
            (head + "approved\n\nGo.", "owner", False),
            (head + "maybe\n\nGo.", "developer", False),
            (head + "approved now\n\nGo.", "developer", False),
            ("Go.\n" + head + "approved", "developer", False),
            (f"{TAG} NOTE role=implementer\n\nGo.", "developer", False),
        ]
        idents = [self.say(1, body, login) for body, login, _ in rows]
        view = self.view()
        self.assertEqual([c["agent_start"] for c in view["comments"]],
                         [valid for _, _, valid in rows])
        # No record names one of them.
        self.assertIsNone(view["start"])
        for ident, (body, _, valid) in zip(idents, rows, strict=True):
            with self.subTest(body=body, ident=ident):
                self.edit(1, start_comment=ident)
                start = self.view()["start"]
                self.assertEqual(start and start["id"],
                                 ident if valid else None)
        # The one that the record names is for another Implementer.
        self.edit(1, start_comment=idents[0], implementer=BRAVO)
        self.assertIsNone(self.view()["start"])

    def test_a_start_without_its_record(self) -> None:
        self.assign()
        record = self.record(1)
        kept = record.read_bytes()
        for damage in (record.unlink, lambda: record.write_text("{")):
            damage()
            view = self.view()
            self.assertIsNone(view["start"])
            self.assertIs(view["comments"][0]["agent_start"], True)
            record.write_bytes(kept)
        self.assertIsNotNone(self.view()["start"])
        for name in (BRAVO, ALFA):
            self.reassign(1, name)
            self.assertNotIn("start_comment", self.read(1))
            self.assertIsNone(self.view()["start"])
        # Given up: the issue has not started, and then starts again.
        self.f.git("worktree", "remove", str(self.root / "issue-1"))
        self.assertEqual(
            (self.view()["implementer"], self.view()["start"]), (None, None))
        self.start(1, "--to", ALFA, branch="again")
        self.assertIsNone(self.view()["start"])

    def test_an_issue_that_is_assigned_again_has_its_own_start(self) -> None:
        first = self.assign(merge="approved")["assignment"]["comment"]
        self.f.git("worktree", "remove", str(self.root / "issue-1"))
        second = self.assign(
            merge="developer", branch="again")["assignment"]["comment"]
        self.assertNotEqual(first, second)
        start = self.view()["start"]
        self.assertEqual((start["id"], start["merge"]), (second, "developer"))

    def test_reassigning_to_the_owner_keeps_the_start(self) -> None:
        comment = self.assign()["assignment"]["comment"]
        self.reassign(1, ALFA)
        self.assertEqual(self.read(1)["start_comment"], comment)

    def test_which_record_is_valid(self) -> None:
        self.start(1, "--to", ALFA)
        for value, valid in (
            (None, True), (1, True), (0, False), (-1, False), (True, False),
            ("1", False), (1.0, False), ([], False),
        ):
            with self.subTest(value=value):
                self.edit(1, start_comment=value)
                self.assertEqual(self.reported(1), [ALFA if valid else None])
                if not valid:
                    self.assertIn(
                        "start_comment is neither null nor a positive"
                        " integer", self.reassign(1, BRAVO, 3)["error"])
        # Version 1, which always names a pull request, has no such field.
        self.edit(1, "implementer", schema_version=1, pr=1, start_comment=1)
        self.assertEqual(self.reported(1), [None])
        self.edit(1, "start_comment")
        self.assertEqual(self.reported(1), [PREFIX])


if __name__ == "__main__":
    unittest.main()
