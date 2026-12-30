"""``inbox`` and the caller's own unfinished issues (#249)."""

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from magi_squad.forge import make_forge
from magi_squad.inbox import WAITS_FOR
from magi_squad.initialization import load_initialized_repository

from tests.forge_support import TASK, finding
from tests.integration.test_events import read_events
from tests.integration.test_implementer_names import (
    CallerFixture, UNREACHABLE,
)
from tests.integration.test_implementers import ALFA, BRAVO, Fixture, PREFIX

CHARLIE = f"{PREFIX}-charlie"
SNAPSHOT = "graphql SquadSnapshot"


class InboxFixture(Fixture):
    def ready(self, *names: str, status: str = "idle") -> None:
        self.f.herdr_settings(implementers=[
            self.agent(name, status=status) for name in names])

    def inbox(self, *options: str, expected: int = 0) -> dict:
        return self.f.cli(
            "inbox", *options, expected=expected, cwd=self.f.repo)

    def entry(self, name: str = ALFA) -> dict:
        found, = [e for e in self.inbox()["implementers"]
                  if e["implementer"] == name]
        return found

    def waiting(self, issue: int = 1) -> tuple:
        """What the inbox says about one issue."""
        found, = [i for e in self.inbox()["implementers"]
                  for i in e["issues"] if i["issue"] == issue]
        return found["next_action"], found["waits_for"], found["check_pane"]

    def publish(self, issue: int = 1) -> None:
        """Push a change to example.py, on which findings can stand, and
        create the pull request."""
        self.f.worktree = self.root / f"issue-{issue}"
        self.f.push("value = 1\nsecond = 2\nthird = 3\n")
        self.create(issue)


class NextActionTests(InboxFixture, unittest.TestCase):
    def test_who_acts_next_for_each_next_action(self) -> None:
        f = self.f
        self.ready(ALFA)
        seen = set()

        def expect(action: str | None, waits_for: str) -> None:
            with self.subTest(action=action):
                self.assertEqual(self.waiting(), (
                    action, waits_for, waits_for == "implementer"))
            seen.add(action)

        def passes(number: int) -> None:
            path = f.repo / ".agent-squad/config.json"
            config = json.loads(path.read_text())
            config["max_review_passes"] = number
            path.write_text(json.dumps(config))

        def pull(**values: object) -> dict:
            """Change the pull request in the forge's model."""
            model = f.read_model()
            kept = {key: model["prs"]["1"].get(key) for key in values}
            model["prs"]["1"].update(values)
            f.save_model(model)
            return kept

        self.start(1, "--to", ALFA)
        expect(None, "implementer")
        self.publish()
        expect("launch_review", "implementer")
        f.cli("reviewer", "launch", "--pr", "1")
        expect("reviewer_live", "reviewer")
        for status, waits_for in (("working", "reviewer"),
                                  ("blocked", "developer")):
            model = f.herdr_model()
            model["agents"][0]["agent_status"] = status
            f.save_herdr(model)
            expect("reviewer_live", waits_for)
        f.review("changes_requested", [finding()])
        f.cli("reviewer", "close", "--pr", "1")
        expect("address_findings", "implementer")
        kept = pull(threads=[])
        expect("open_threads", "implementer")
        pull(**kept)
        f.reply("REV-1", "A choice.", disposition="needs-human")
        expect("needs_decision", "developer")
        f.decision(fid="REV-1")
        expect("push", "implementer")
        f.cli("stop", "post", "--as", "reviewer", "--pr", "1", "--head",
              f.git("rev-parse", "HEAD", cwd=f.worktree), "--reason",
              "scope", "--body", f.write("stop.md", "Stop."))
        expect("stopped", "developer")
        f.decision(kind="continuation")
        passes(1)
        expect("checkpoint", "implementer")
        passes(3)
        f.reply("REV-1", "Wrong.", disposition="rejected")
        f.reply("REV-1", "Right.", verification="rejection-accepted")
        f.decision(task=TASK.replace("Exercise", "Amend"))
        f.review("approved")
        expect("approved", "developer")
        f.decision(merge_instruction="record", body="> Start issue #1.")
        expect("merge", "implementer")
        kept = pull(state="closed")
        expect("closed", "developer")
        pull(**kept)
        with patch.dict(os.environ, f.env, clear=True):
            make_forge(load_initialized_repository(f.repo),
                       "implementer").merge(1, f.git(
                           "rev-parse", "HEAD", cwd=f.worktree), "merge")
        expect("merged", "implementer")
        self.assertEqual(seen, {None, *WAITS_FOR})


class OwnerStateTests(InboxFixture, unittest.TestCase):
    """How the state of the agent that should act changes ``waits_for``."""

    def sessions(self, *others: dict, **settings: object) -> None:
        """The session ``fixture`` and the further ones ``s0``, ``s1``."""
        model = self.f.herdr_model()
        model["sessions"] = {}
        model["settings"] = {}
        self.f.save_herdr(model)
        self.f.herdr_settings(**settings)
        for number, other in enumerate(others):
            self.f.herdr_session(f"s{number}", **other)

    def alfa(self, status: str = "idle", **values: object) -> dict:
        return {"implementers": [self.agent(ALFA, status=status, **values)]}

    def test_an_issue_without_a_pull_request(self) -> None:
        self.start(1, "--to", ALFA)
        nobody = {"implementers": []}
        unread = {"unreachable": True}
        for label, first, others, state, waits_for, pane in (
            *((status, self.alfa(status), (), status, "implementer", pane)
              for status, pane in (("idle", True), ("done", True),
                                   ("working", False), ("unknown", False))),
            ("starting", self.alfa(kind=None), (), "starting",
             "implementer", False),
            ("blocked", self.alfa("blocked"), (), "blocked", "developer",
             False),
            ("absent", nobody, (), None, "developer", False),
            ("another kind", self.alfa(kind="claude"), (), "idle",
             "developer", False),
            ("another repository", self.alfa(cwd=str(self.f.root)), (), None,
             "developer", False),
            ("no directory", self.alfa(cwd=None), (), None, "implementer",
             False),
            ("absent, one unread", nobody, (unread,), None, "implementer",
             False),
            ("ready, one unread", self.alfa(), (unread,), "idle",
             "implementer", True),
            ("two ready", self.alfa(), (self.alfa("done"),), "idle",
             "implementer", True),
            ("ready and at work", self.alfa(), (self.alfa("working"),),
             "working", "implementer", False),
            ("ready and blocked", self.alfa(), (self.alfa("blocked"),),
             "blocked", "developer", False),
            ("ready and starting", self.alfa(), (self.alfa(kind=None),),
             "starting", "implementer", False),
            ("unknown and starting", self.alfa(kind=None),
             (self.alfa("unknown"),), "unknown", "implementer", False),
        ):
            with self.subTest(label):
                self.sessions(*others, **first)
                self.assertEqual(self.entry(), {
                    "implementer": ALFA, "state": state, "free": False,
                    "issues": [{
                        "issue": 1, "pr": None,
                        "worktree": str(self.root / "issue-1"),
                        "next_action": None, "waits_for": waits_for,
                        "check_pane": pane, "error": None}]})

    def test_a_review_that_can_start(self) -> None:
        """Whether ``status`` could look for a Reviewer (§8.2)."""
        self.start(1, "--to", ALFA)
        self.publish()
        nobody = {"implementers": []}
        unread = {"unreachable": True}
        bravo = {"implementers": [self.agent(BRAVO, status="idle")]}
        for label, first, others, waits_for, pane, sessions in (
            ("one session", self.alfa(), (), "implementer", True, []),
            ("another one unread", self.alfa(), (unread,), "implementer",
             True, ["s0"]),
            ("two sessions", self.alfa(), (bravo,), None, False, []),
            ("two sessions, blocked", self.alfa("blocked"), (bravo,),
             "developer", False, []),
            ("two sessions, gone", bravo, (bravo,), "developer", False, []),
            ("the only one unread", unread, (), None, False, ["fixture"]),
            ("no match beside an unread one", nobody, (unread,), None, False,
             ["s0"]),
            ("nobody", nobody, (), "developer", False, []),
            ("only one that starts", self.alfa(kind=None), (), None, False,
             []),
            ("one that starts beside another", {"implementers": [
                self.agent(ALFA, kind=None), *bravo["implementers"]]}, (),
             "implementer", False, []),
            ("no listing", {"session_list_failure": True}, (), None, False,
             [None]),
        ):
            with self.subTest(label):
                self.sessions(*others, **first)
                self.assertEqual(
                    self.waiting(), ("launch_review", waits_for, pane))
                found = self.inbox()["unread_sessions"]
                self.assertEqual([u["session"] for u in found], sessions)
                for unreadable in found:
                    self.assertIn(
                        UNREACHABLE if unreadable["session"]
                        else "no session listing", unreadable["reason"])

    def test_a_reviewer_that_changes_after_the_listing(self) -> None:
        """REV-3 of PR #277: whether the Reviewer is there and whether it is
        blocked come from one read."""
        f = self.f
        self.ready(ALFA)
        self.start(1, "--to", ALFA)
        self.publish()
        name = f.cli("reviewer", "launch", "--pr", "1")["name"]
        for listed, read, waits_for in (
            ("working", "blocked", "developer"),
            ("blocked", "working", "reviewer"),
        ):
            with self.subTest(listed=listed, read=read):
                model = f.herdr_model()
                model["agents"][0]["agent_status"] = listed
                f.save_herdr(model)
                f.herdr_settings(read_states={name: read})
                calls = len(self.herdr_calls())
                self.assertEqual(
                    self.waiting(), ("reviewer_live", waits_for, False))
                self.assertEqual(
                    [c for c in self.herdr_calls()[calls:]
                     if c[:2] == ["agent", "get"]], [["agent", "get", name]])

    def test_a_pull_request_that_cannot_be_read(self) -> None:
        self.start(1, "--to", ALFA)
        self.publish()
        self.start(2, "--to", ALFA, "--accept-unfinished")
        self.f.settings(call_failures={SNAPSHOT: "gh: HTTP 502"})
        for status in ("idle", "blocked"):
            self.ready(ALFA, status=status)
            first, second = self.entry()["issues"]
            self.assertIn("HTTP 502", first.pop("error"))
            self.assertEqual(first, {
                "issue": 1, "pr": 1, "worktree": str(self.root / "issue-1"),
                "next_action": None, "waits_for": None, "check_pane": False})
            self.assertEqual(second["waits_for"], (
                "implementer" if status == "idle" else "developer"))


class ListingTests(InboxFixture, unittest.TestCase):
    """Whom the command lists, and what it leaves alone."""

    def test_who_is_listed_and_who_is_free(self) -> None:
        f = self.f
        self.start(2, "--to", BRAVO)
        f.herdr_settings(implementers=[
            self.agent(CHARLIE, status="done"),
            self.agent(ALFA, status="idle"),
            self.agent("planner", status="idle"),
            self.agent(None, status="idle"),
            self.agent(PREFIX, status="idle", kind="claude"),
            self.agent(f"{PREFIX}-delta", kind=None),
            self.agent(f"{PREFIX}-echo", status="idle"),
            self.agent(f"{PREFIX}-golf", status="working"),
            self.agent(f"{PREFIX}-hotel", status="idle", cwd=str(f.root)),
        ])
        f.herdr_session("other", implementers=[
            self.agent(f"{PREFIX}-echo", status="working"),
            self.agent(f"{PREFIX}-foxtrot", status="idle")])
        found = self.inbox()
        self.assertEqual(found["unread_sessions"], [])
        self.assertEqual(
            [(e["implementer"], e["state"], e["free"], len(e["issues"]))
             for e in found["implementers"]], [
                (PREFIX, "idle", False, 0),
                (ALFA, "idle", True, 0),
                (BRAVO, None, False, 1),
                (CHARLIE, "done", True, 0),
                (f"{PREFIX}-delta", "starting", False, 0),
                (f"{PREFIX}-echo", "working", False, 0),
                (f"{PREFIX}-foxtrot", "idle", True, 0),
                (f"{PREFIX}-golf", "working", False, 0)])
        for name, listed in ((ALFA, [ALFA]), (BRAVO, [BRAVO]),
                             (f"{PREFIX}-zulu", [])):
            limited = self.inbox("--implementer", name)["implementers"]
            self.assertEqual([e["implementer"] for e in limited], listed)
            self.assertEqual(limited, [
                e for e in found["implementers"]
                if e["implementer"] == name])
        for name in ("planner", ""):
            self.assertEqual(
                self.inbox("--implementer", name, expected=1)["error"],
                f"error: --implementer {name!r} is no Implementer name and"
                " owns no unfinished issue")
        # An owner outside the present prefix still owns its issue.
        self.configure("dev")
        self.assertEqual(
            [e["implementer"] for e in self.inbox(
                "--implementer", BRAVO)["implementers"]], [BRAVO])
        self.inbox("--implementer", ALFA, expected=1)

    def test_every_state_is_null_without_a_listing(self) -> None:
        self.start(1, "--to", ALFA)
        self.f.herdr_settings(session_list_failure=True)
        found = self.inbox()
        self.assertEqual(
            [(e["implementer"], e["state"], e["free"])
             for e in found["implementers"]], [(ALFA, None, False)])
        self.assertEqual(found["implementers"][0]["issues"][0]["waits_for"],
                         "implementer")
        unread, = found["unread_sessions"]
        self.assertIsNone(unread["session"])
        self.assertIn("no session listing", unread["reason"])

    def files(self) -> dict[str, bytes]:
        """The repository's own files, without what a fetch alone writes."""
        return {
            str(path): path.read_bytes()
            for path in sorted(self.f.repo.rglob("*"))
            if path.is_file() and path.name not in ("FETCH_HEAD", "index")
            and "objects" not in path.parts}

    def store(self) -> Path:
        """Where the CLI records its events (docs/events.md)."""
        return self.f.root / "state/agent-squad/events"

    def test_it_changes_only_what_status_changes(self) -> None:
        f = self.f
        self.ready(ALFA)
        self.start(1, "--to", ALFA)
        self.publish()
        f.git("switch", "-q", "--detach")
        moved = f.git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m",
                      "test: move the base")
        f.git("push", "-q", "origin", f"{moved}:refs/heads/main")
        f.git("update-ref", "refs/remotes/origin/main", f"{moved}^")
        before, files = self.everything(), self.files()
        old = len(read_events(self.store()))
        self.inbox()
        self.assertEqual(self.everything(), before)
        self.assertEqual(f.git("rev-parse", "origin/main"), moved)
        changed = {Path(p).relative_to(f.repo).as_posix() for p, _ in
                   files.items() ^ self.files().items()}
        self.assertLessEqual(changed, {
            ".git/refs/remotes/origin/main",
            ".git/logs/refs/remotes/origin/main"})
        event, = read_events(self.store())[old:]
        self.assertEqual(
            [event[key] for key in ("group", "command", "role", "pr",
                                    "issue", "exit_code", "outcome")],
            ["inbox", None, None, None, None, 0, None])

    def plain(self) -> str:
        result = self.f.run([sys.executable, "-m", self.f.package, "inbox"])
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def test_the_plain_output(self) -> None:
        f = self.f
        f.herdr_settings(implementers=[])
        self.assertEqual(
            self.plain(), "No Implementer was found, and no unfinished"
            " issue.\n")
        self.ready(ALFA, CHARLIE)
        for issue, name in ((1, ALFA), (2, ALFA), (3, BRAVO)):
            self.start(issue, "--to", name, "--accept-unfinished")
        self.publish()
        tree = self.root / "issue-"
        first = (f"{ALFA}: idle\n"
                 f"  Issue #1, PR #1, {tree}1: ")
        rest = (f"  Issue #2, no PR, {tree}2: waits for the Implementer;"
                f" look at the pane of {ALFA}\n"
                f"{BRAVO}: no agent seen\n"
                f"  Issue #3, no PR, {tree}3: waits for the ")
        self.assertEqual(self.plain(), (
            f"{first}launch_review, waits for the Implementer; look at the"
            f" pane of {ALFA}\n{rest}Developer\n"
            f"{CHARLIE}: idle, free\n"))
        f.herdr_session("other", unreachable=True)
        f.settings(call_failures={SNAPSHOT: "gh: HTTP 502"})
        shown = self.plain()
        self.assertTrue(
            shown.startswith(f"{first}could not be read: "), shown)
        self.assertTrue(shown.endswith(
            f"{rest}Implementer\n{CHARLIE}: idle, free\n"
            f"The Herdr session other could not be read: {UNREACHABLE}\n"),
            shown)
        f.settings(call_failures={})
        f.herdr_session("other", implementers=[
            self.agent(BRAVO, status="working")])
        self.assertIn(
            f"{first}launch_review, not known who acts next, because a"
            " Reviewer may be at work\n", self.plain())
        f.herdr_settings(session_list_failure=True)
        self.assertIn("The Herdr sessions could not be listed: ",
                      self.plain())


class OwnUnfinishedTests(CallerFixture, unittest.TestCase):
    """Part 5: ``implementer name`` lists the caller's own issues."""

    def test_none_one_and_two(self) -> None:
        f = self.f
        self.start(3, "--to", BRAVO)
        self.called_by(ALFA, self.agent(BRAVO))
        expected: list[dict] = []
        shown = f"{ALFA}\n"
        for issue in (None, 2, 1):
            if issue is not None:
                self.start(issue, "--to", ALFA, "--accept-unfinished")
                worktree = str(self.root / f"issue-{issue}")
                entry = {"issue": issue, "pr": None, "worktree": worktree}
                if issue == 2:
                    self.push(2)
                    entry["pr"] = self.create(2)["number"]
                expected = [entry, *expected]
            with self.subTest(own=len(expected)):
                self.assertEqual(f.cli(
                    "implementer", "name", cwd=f.repo), {
                        "implementer": ALFA, "session": "fixture",
                        "pane": "own", "own_unfinished": expected,
                        "left_unfinished": []})
                result = f.run([sys.executable, "-m", f.package,
                                "implementer", "name"])
                self.assertEqual(result.stdout, shown + "".join(
                    f"Issue #{e['issue']} is unfinished and yours: "
                    + (f"PR #{e['pr']}" if e["pr"] else "no PR")
                    + f", {e['worktree']}\n" for e in expected))


if __name__ == "__main__":
    unittest.main()
