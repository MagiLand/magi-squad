"""The Coordinator: its launch, the line to it, the wait of ``inbox``, its
row in ``doctor``, and an assignment from its pane (#243)."""

import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from magi_squad import inbox
from magi_squad.initialization import (
    NAME_WORDS, load_initialized_repository,
)

from tests._support import FakeClock
from tests.forge_support import ForgeFixture, ForgejoFixture
from tests.integration.test_events import read_events
from tests.integration.test_implementer_names import (
    CallerFixture, NO_PROCESS, UNREACHABLE,
)
from tests.integration.test_implementers import ALFA, BRAVO, Fixture, PREFIX

NAME = "coordinator"
STARTS = "The Coordinator coordinator starts in this pane"


class CoordinatorFixture(CallerFixture):
    """The configuration has the entry. Its kind is not that of the
    Implementers, so that a mix-up shows."""

    def setUp(self) -> None:
        super().setUp()
        self.entry(agent_name=NAME, kind="claude")

    def entry(self, **values: object) -> None:
        """Set the object ``coordinator``, or without values remove it."""
        path = self.f.repo / ".agent-squad/config.json"
        config = json.loads(path.read_text())
        config.pop("coordinator", None)
        if values:
            config["coordinator"] = values
        path.write_text(json.dumps(config))

    def one(self, **values: object) -> dict:
        return self.agent(
            values.pop("name", NAME), **{"kind": "claude", **values})

    def forge_calls(self) -> list:
        return self.f.read_model()["calls"]


class LaunchTests(CoordinatorFixture, unittest.TestCase):
    """As for ``implementer launch``: the helper holds the standard error of
    the command, so ``launch`` returns once the helper has ended."""

    def setUp(self) -> None:
        super().setUp()
        self.running()
        self.f.herdr_settings(shells={"own": os.getpid()})
        model = self.f.herdr_model()
        model["panes"] = [{"pane_id": "own", "cwd": str(self.f.repo)}]
        self.f.save_herdr(model)
        self.f.inherit_herdr("fixture")
        self.f.env["HERDR_PANE_ID"] = "own"

    def launch(
        self, *options: str, expected: int = 0, cwd: Path | None = None,
    ) -> tuple[str, str]:
        result = self.f.run(
            [sys.executable, "-m", self.f.package, NAME, "launch", *options],
            cwd=cwd or self.f.repo)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout, result.stderr

    def starts(self, session: str | None = None) -> list[list[str]]:
        model = self.f.herdr_model()
        model = model if session is None else model["sessions"][session]
        return [c[2:] for c in model.get("calls", [])
                if c[:2] == ["agent", "start"] and "--help" not in c]

    def again(self) -> None:
        model = self.f.herdr_model()
        model.update(agents=[], calls=[])
        for key in ("implementers", "start_busy", "start_failure",
                    "start_state", "start_not_ready", "taken_names"):
            model["settings"].pop(key, None)
        model["settings"]["implementers"] = []
        self.f.save_herdr(model)

    def refused(self, *says: str, options: tuple[str, ...] = (),
                cwd: Path | None = None) -> None:
        output, error = self.launch(*options, expected=1, cwd=cwd)
        self.assertEqual(output, "")
        for text in says:
            self.assertIn(text, error)
        self.assertEqual(len(error.splitlines()), 1, error)
        self.assertRegex(error, "^error: (coordinator launch|the Coord)")
        self.assertNotIn("Implementer", error)
        self.assertNotIn("implementer launch", error)
        self.assertEqual(
            (self.starts(), self.f.herdr_model()["agents"]), ([], []))

    def test_it_starts_with_the_configured_name_and_kind(self) -> None:
        forge = self.forge_calls()
        for options, given in (
            ((), []),
            (("--",), []),
            (("--", "--model", "a b", ""), ["--", "--model", "a b", ""]),
            (("--", "--", "one", "--", "--json", "-h", "$HOME; true"),
             ["--", "--", "one", "--", "--json", "-h", "$HOME; true"]),
        ):
            with self.subTest(options=options):
                self.again()
                output, error = self.launch("--json", *options)
                self.assertEqual((json.loads(output), error), ({
                    "coordinator": NAME, "session": "fixture",
                    "pane": "own", "kind": "claude",
                    "unread_sessions": []}, ""))
                self.assertEqual(self.starts(), [
                    [NAME, "--kind", "claude", "--pane", "own", *given]])
        self.assertEqual(self.forge_calls(), forge)
        self.again()
        self.entry(agent_name="planner_2-x", kind="codex")
        self.assertEqual(self.launch(), (
            "The Coordinator planner_2-x starts in this pane, own of the"
            " Herdr session fixture, with the kind codex.\n", ""))
        self.assertEqual(self.starts(), [
            ["planner_2-x", "--kind", "codex", "--pane", "own"]])
        # Without the separator nothing reaches the agent, and the options
        # of the other launch are none of this one.
        self.again()
        for stray in ("one", "--model", "--kind=codex"):
            self.assertIn(stray, self.launch(stray, expected=2)[1])
        self.assertEqual(self.starts(), [])

    def test_the_implementers_do_not_matter(self) -> None:
        """No check on the Implementers of another session, and none on
        their free names."""
        self.f.herdr_session("other", implementers=[self.agent(ALFA)])
        self.f.herdr_settings(implementers=[
            self.agent(name) for name in (PREFIX, *(
                f"{PREFIX}-{word}" for word in NAME_WORDS))])
        self.assertTrue(self.launch()[0].startswith(STARTS))
        self.assertEqual(len(self.starts()), 1)

    def test_the_checkout_the_entry_and_the_pane(self) -> None:
        f = self.f
        f.git("worktree", "add", "-q", "--detach", str(f.root / "linked"))
        self.refused(
            "coordinator launch works only in the primary checkout,"
            f" {f.repo}, not in the linked worktree {f.root / 'linked'}",
            cwd=f.root / "linked")
        self.entry()
        self.refused("coordinator launch needs the object coordinator in the"
                     " configuration")
        self.entry(agent_name=NAME, kind="claude")
        f.herdr_settings(shells={"own": os.getpid(), "other": NO_PROCESS})
        for name, key, value, says in (
            ("no socket", "HERDR_SOCKET_PATH", None,
             "coordinator launch runs in a Herdr pane"),
            ("no pane", "HERDR_PANE_ID", None,
             "coordinator launch runs in a Herdr pane"),
            ("no session", "HERDR_SOCKET_PATH", f.herdr_socket("absent"),
             "HERDR_SOCKET_PATH names no running Herdr session"),
            ("another pane", "HERDR_PANE_ID", "other",
             "cannot show that this command runs in the pane other"),
        ):
            with self.subTest(name):
                before = f.env.pop(key)
                if value is not None:
                    f.env[key] = value
                self.refused(says)
                f.env[key] = before

    def test_a_coordinator_that_is_there_already(self) -> None:
        f = self.f
        elsewhere = str(f.root)
        for name, agent, says in (
            ("runs", self.one(), "is working already"),
            ("another kind", self.one(kind="codex", status="idle"),
             "is idle already"),
            ("starting", self.one(kind=None), "is starting already"),
            ("another repository", self.one(cwd=elsewhere), None),
            ("another name", self.one(name="planner"), None),
        ):
            for session in ("fixture", "other"):
                with self.subTest(name, session=session):
                    self.again()
                    self.forget_sessions()
                    self.settings(
                        None if session == "fixture" else session,
                        implementers=[agent])
                    if says is not None:
                        self.refused(
                            f"the Coordinator '{NAME}' of this repository"
                            f" {says}, in the Herdr session {session}")
                    elif session == "fixture" and agent["name"] == NAME:
                        # Herdr gives a name once in a session.
                        self.refused(
                            f"the Coordinator's name '{NAME}' is taken: a"
                            " live agent of the Herdr session fixture has"
                            " it")
                    else:
                        self.launch()
                        self.assertEqual(len(self.starts()), 1)

    def test_a_session_that_cannot_be_read(self) -> None:
        self.f.herdr_session("other", unreachable=True)
        output, _ = self.launch("--json")
        self.assertEqual(json.loads(output)["unread_sessions"], [
            {"session": "other", "reason": UNREACHABLE}])
        self.assertEqual(len(self.starts()), 1)
        self.again()
        self.assertIn("A Coordinator may already run in the Herdr session"
                      f" other, which could not be read: {UNREACHABLE}\n",
                      self.launch()[0])
        self.again()
        self.f.herdr_settings(agent_list_failure="fixture listing failed")
        self.refused("the agents of the Herdr session fixture cannot be"
                     " listed:", "fixture listing failed")

    def test_a_start_that_fails_prints_one_line(self) -> None:
        f = self.f
        for name, settings, says in (
            ("fails", {"start_failure": True},
             "herdr agent start failed (agent_start_failed): fixture agent"
             " exited during startup"),
            ("waits for an answer", {"start_not_ready": True}, None),
            ("busy for a while", {"start_busy": 2}, None),
            ("busy to the end", {"start_busy": 1000},
             "herdr agent start failed (agent_pane_busy): fixture shell is"
             " still starting"),
            ("timeout", {"start_state": "working"},
             "herdr agent start failed (timeout): timed out waiting for"
             " agent startup; if the program still runs in this pane, it has"
             " no name: exit it and launch again"),
            ("taken since", {"taken_names": [NAME]},
             f"the Coordinator's name '{NAME}' is taken: a live agent of the"
             " Herdr session fixture has it"),
        ):
            with self.subTest(name):
                self.again()
                f.herdr_settings(**settings)
                store = Path(f.env["XDG_STATE_HOME"]) / "agent-squad/events"
                events = len(read_events(store))
                output, error = self.launch()
                self.assertTrue(output.startswith(STARTS))
                self.assertEqual(error, "" if says is None else (
                    f"\nmagi-squad: the Coordinator did not start: {says}\n"))
                self.assertEqual(
                    [(e["group"], e["command"], e["exit_code"])
                     for e in read_events(store)[events:]],
                    [(NAME, "launch", 0)])

    def test_the_help_says_who_runs_it(self) -> None:
        output = " ".join(self.launch("--help")[0].split())
        self.assertIn("[--json] [-- AGENT_ARGUMENT ...]", output)
        self.assertIn("Only the Developer runs it. The exit code covers the"
                      " checks before the start only", output)


class NotifyTests(CoordinatorFixture, unittest.TestCase):
    def notify(self, *more: str, implementer: str = ALFA,
               event: str = "merged", expected: int = 0,
               cwd: Path | None = None) -> dict:
        return self.f.cli(
            NAME, "notify", "--issue", "7", "--implementer", implementer,
            "--event", event, *more, expected=expected,
            cwd=cwd or self.f.repo)

    def all_prompts(self) -> list[tuple[str, list[str]]]:
        """Each prompt with the session that got it."""
        model = self.f.herdr_model()
        states = {"fixture": model, **model.get("sessions", {})}
        return [(name, call[2:]) for name, state in states.items()
                for call in state.get("calls", [])
                if call[:2] == ["agent", "prompt"] and "--help" not in call]

    def forget_calls(self) -> None:
        model = self.f.herdr_model()
        for state in (model, *model["sessions"].values()):
            state["calls"] = []
        self.f.save_herdr(model)

    def test_a_line_is_sent(self) -> None:
        self.start(1, "--to", ALFA)
        forge = self.forge_calls()
        for state in ("idle", "done", "working"):
            for session in ("fixture", "other"):
                for kind, prefix in (("claude", "/"), ("codex", "$")):
                    for cwd in (self.f.repo, self.root / "issue-1"):
                        with self.subTest(state=state, session=session,
                                          kind=kind, cwd=cwd.name):
                            self.forget_sessions()
                            self.entry(agent_name=NAME, kind=kind)
                            self.running(ALFA)
                            agents = [self.one(kind=kind, status=state)]
                            if session == "fixture":
                                self.f.herdr_settings(implementers=[
                                    self.agent(ALFA), *agents])
                            else:
                                self.f.herdr_session(
                                    session, implementers=agents)
                            self.forget_calls()
                            line = (f"{prefix}squad-coordinator issue=7"
                                    f" implementer={ALFA} event=waiting")
                            self.assertEqual(
                                self.notify(event="waiting", cwd=cwd), {
                                    "issue": 7, "implementer": ALFA,
                                    "event": "waiting", "coordinator": NAME,
                                    "sent": True, "reason": None,
                                    "message": line})
                            self.assertEqual(
                                self.all_prompts(), [(session, [NAME, line])])
        self.assertEqual(self.forge_calls(), forge)

    def test_no_implementer_needs_to_run(self) -> None:
        """The line does not go through the Implementers' session."""
        self.f.herdr_settings(implementers=[self.one()])
        self.assertTrue(self.notify(implementer=PREFIX)["sent"])

    def test_nothing_is_sent(self) -> None:
        f = self.f
        forge = self.forge_calls()
        cannot = "the Coordinator in the Herdr session fixture cannot take a"
        for name, agents, others, says in (
            ("none", [], {}, "no Coordinator was found in any running Herdr"
             " session"),
            ("another repository", [self.one(cwd=str(f.root))], {},
             "no Coordinator was found in any running Herdr session"),
            ("a session that cannot be read", [], {"unreachable": True},
             "no Coordinator was found; these Herdr sessions could not be"
             f" read: other ({UNREACHABLE})"),
            ("two", [self.one()], {"implementers": [self.one()]},
             "2 agents have the Coordinator's name, in the Herdr sessions"
             " fixture, other"),
            ("one of two has no usable directory", [self.one()],
             {"implementers": [self.one(cwd=f"{f.repo}/absent/..")]},
             "2 agents have the Coordinator's name"),
            ("blocked", [self.one(status="blocked")], {},
             f"{cannot} line: it is blocked"),
            ("unknown", [self.one(status="unknown")], {},
             f"{cannot} line: Herdr does not know its state"),
            ("starting", [self.one(kind=None)], {},
             f"{cannot} line: it is still starting"),
            ("another kind", [self.one(kind="codex")], {},
             f"{cannot} line: it has the kind 'codex', not 'claude'"),
            ("no usable directory",
             [self.one(cwd=f"{f.repo}/absent/..")], {},
             f"{cannot} line: Herdr reports no usable working directory"),
        ):
            with self.subTest(name):
                self.forget_sessions()
                f.herdr_settings(implementers=[self.agent(ALFA), *agents])
                if others:
                    f.herdr_session("other", **others)
                result = self.notify()
                self.assertEqual(
                    (result["sent"], result["message"]),
                    (False, f"/squad-coordinator issue=7 implementer={ALFA}"
                     " event=merged"))
                self.assertIn(says, result["reason"])
                self.assertEqual(self.all_prompts(), [])
        self.assertEqual(self.forge_calls(), forge)

    def test_an_agent_of_another_repository_is_passed_over(self) -> None:
        self.f.herdr_settings(implementers=[self.one(cwd=str(self.f.root))])
        self.f.herdr_session("other", implementers=[self.one()])
        self.assertTrue(self.notify()["sent"])
        self.assertEqual([s for s, _ in self.all_prompts()], ["other"])

    def test_refusals(self) -> None:
        self.f.herdr_settings(implementers=[self.one()])
        for name in ("planner", NAME, f"{PREFIX}-one", "reviewer-pr1", ""):
            with self.subTest(name):
                self.assertIn(
                    f"--implementer {name!r} is no name that an Implementer",
                    self.notify(implementer=name, expected=1)["error"])
        for event in ("closed", ""):
            result = self.f.run(
                [sys.executable, "-m", self.f.package, NAME, "notify",
                 "--issue", "7", "--implementer", ALFA, "--event", event])
            self.assertEqual(result.returncode, 2, result.stderr)
        self.entry()
        self.assertIn("coordinator notify needs the object coordinator",
                      self.notify(expected=1)["error"])
        self.assertEqual(self.all_prompts(), [])

    def test_a_herdr_that_fails_is_an_error(self) -> None:
        """Without the list of sessions nobody knows whether one runs."""
        self.f.herdr_settings(session_list_failure=True)
        self.assertIn("herdr session list", self.notify(expected=1)["error"])
        self.f.herdr_settings(
            session_list_failure=False, prompt_failure=True,
            implementers=[self.one()])
        self.assertIn(
            "fixture prompt failed", self.notify(expected=1)["error"])
        # It is not sent a second time.
        self.assertEqual(len(self.all_prompts()), 1)

    def test_the_plain_output(self) -> None:
        def plain() -> str:
            return self.f.run(
                [sys.executable, "-m", self.f.package, NAME, "notify",
                 "--issue", "7", "--implementer", ALFA, "--event",
                 "merged"]).stdout

        self.assertEqual(plain(), (
            "Nothing was sent: no Coordinator was found in any running Herdr"
            " session.\n"))
        self.f.herdr_settings(implementers=[self.one()])
        self.assertEqual(plain(), (
            f"Sent to the Coordinator {NAME}: /squad-coordinator issue=7"
            f" implementer={ALFA} event=merged\n"))


class WaitFreeTests(CoordinatorFixture, unittest.TestCase):
    """The wait itself, with a clock that only advances when it sleeps."""

    def waited(self, seconds: int = 120, change: dict | None = None,
               at: int = 1) -> tuple[float, dict]:
        """How long the command waits, and its answer. At the ``at``-th
        sleep the settings ``change`` take effect."""
        forge = self.forge_calls()
        sleeps = []

        def on_sleep() -> None:
            sleeps.append(self.forge_calls())
            if change is not None and len(sleeps) == at:
                self.f.herdr_settings(**change)

        clock = FakeClock(on_sleep)
        with patch.object(inbox, "time", clock):
            result = self.here("inbox", "--wait-free", str(seconds))
        # While it waits it calls the forge for nothing.
        self.assertEqual(sleeps, [forge] * len(sleeps))
        return clock.now, result

    def states(self, result: dict) -> dict:
        return {e["implementer"]: (e["state"], e["free"])
                for e in result["implementers"]}

    def test_no_wait(self) -> None:
        for name, agents, expected in (
            ("all free", [self.agent(ALFA, status="idle"),
                          self.agent(BRAVO, status="done")],
             {ALFA: ("idle", True), BRAVO: ("done", True)}),
            ("nobody runs", [], {}),
            ("blocked", [self.agent(ALFA, status="blocked")],
             {ALFA: ("blocked", False)}),
            ("not known", [self.agent(ALFA, status="unknown")],
             {ALFA: ("unknown", False)}),
            ("another kind", [self.agent(ALFA, kind="claude")],
             {ALFA: ("working", False)}),
            ("another repository", [self.agent(ALFA, cwd=str(self.f.root))],
             {}),
            ("the Coordinator itself", [self.one()], {}),
        ):
            with self.subTest(name):
                self.f.herdr_settings(implementers=agents)
                waited, result = self.waited()
                self.assertEqual(
                    (waited, self.states(result)), (0, expected))

    def test_one_becomes_free(self) -> None:
        for name, before in (
            ("working", {"status": "working"}), ("starting", {"kind": None}),
        ):
            with self.subTest(name):
                self.f.herdr_settings(implementers=[
                    self.agent(ALFA, **before),
                    self.agent(BRAVO, status="idle")])
                waited, result = self.waited(change={"implementers": [
                    self.agent(ALFA, status="done"),
                    self.agent(BRAVO, status="idle")]}, at=3)
                self.assertEqual((waited, self.states(result)), (
                    6, {ALFA: ("done", True), BRAVO: ("idle", True)}))

    def test_the_time_ends(self) -> None:
        for name, values, state in (
            ("working", {"status": "working"}, "working"),
            ("starting", {"kind": None}, "starting"),
        ):
            with self.subTest(name):
                self.f.herdr_settings(
                    implementers=[self.agent(ALFA, **values)])
                waited, result = self.waited(5)
                self.assertEqual((waited, self.states(result)),
                                 (5, {ALFA: (state, False)}))

    def test_one_with_an_unfinished_issue(self) -> None:
        self.start(1, "--to", ALFA)
        self.f.herdr_settings(implementers=[
            self.agent(ALFA), self.agent(BRAVO, status="idle")])
        waited, result = self.waited()
        self.assertEqual((waited, self.states(result)), (
            0, {ALFA: ("working", False), BRAVO: ("idle", True)}))

    def test_an_issue_that_starts_while_it_waits(self) -> None:
        """The answer does not call its Implementer free."""
        self.f.herdr_settings(implementers=[
            self.agent(ALFA), self.agent(BRAVO, status="idle")])

        def on_sleep() -> None:
            if len(clock.sleeps) == 1:
                self.start(1, "--to", BRAVO)

        clock = FakeClock(on_sleep)
        with patch.object(inbox, "time", clock):
            result = self.here("inbox", "--wait-free", "4")
        self.assertEqual((clock.now, self.states(result)), (
            4, {ALFA: ("working", False), BRAVO: ("idle", False)}))
        self.assertEqual(
            [[i["issue"] for i in e["issues"]]
             for e in result["implementers"]], [[], [1]])

    def test_the_herdr_calls_share_the_time(self) -> None:
        """The limit binds all calls of the wait together (REV-1 of #285).
        Three sessions list their agents; each listing takes ``seconds`` of
        the clock, or all of its time when it has less."""
        self.running(ALFA)
        for name in ("one", "two"):
            self.f.herdr_session(name)
        real = subprocess.run
        for seconds, during in (
            (60, [(0, 5)]), (2, [(0, 5), (2, 3), (4, 1)]),
        ):
            calls = []

            def slow(command: list, *args: object, **options: object):
                if command[1:3] == ["session", "list"]:
                    calls.append((clock.now, options["timeout"]))
                if command[1:3] == ["agent", "list"]:
                    given = options["timeout"]
                    calls.append((clock.now, given))
                    if given < 45:
                        clock.now += min(seconds, given)
                        if seconds > given:
                            raise subprocess.TimeoutExpired(command, given)
                return real(command, *args, **options)

            with self.subTest(seconds=seconds):
                clock = FakeClock()
                with patch.object(inbox, "time", clock), patch.object(
                        subprocess, "run", slow):
                    result = self.here("inbox", "--wait-free", "5")
                # The session list, then the agent lists; after the wait the
                # inbox is read as always.
                self.assertEqual(calls, [(0, 5), *during, *[(5, 45)] * 4])
                self.assertEqual(self.states(result),
                                 {ALFA: ("working", False)})

    def test_the_list_of_the_worktrees_shares_the_time(self) -> None:
        """Git runs in the wait too (REV-13 of #285). A list that hangs ends
        with the time, and one that fails ends the wait; the reading of the
        inbox that follows is as always."""
        self.running(ALFA)
        real = subprocess.run
        for name, hangs, waited in (("hangs", True, 3), ("fails", False, 0)):
            calls = []

            def git(command: list, *args: object, **options: object):
                if command[:3] != ["git", "worktree", "list"]:
                    return real(command, *args, **options)
                # The first two find the repository, before the wait.
                calls.append((clock.now, options["timeout"]))
                if options["timeout"] < 45:
                    if not hangs:
                        return subprocess.CompletedProcess(
                            command, 1, b"", b"fixture git failed")
                    clock.now += options["timeout"]
                    raise subprocess.TimeoutExpired(
                        command, options["timeout"])
                return real(command, *args, **options)

            with self.subTest(name):
                clock = FakeClock()
                with patch.object(inbox, "time", clock), patch.object(
                        subprocess, "run", git):
                    result = self.here("inbox", "--wait-free", "3")
                self.assertEqual(clock.now, waited)
                during = [c for c in calls if c[1] < 45]
                self.assertEqual(during, [(0, 3)])
                self.assertEqual(calls[-1], (waited, 45))
                self.assertEqual(self.states(result),
                                 {ALFA: ("working", False)})
                self.assertEqual(result["unread_sessions"], [])

    def test_every_program_of_the_wait_has_its_limit(self) -> None:
        """Also with an ownership record, which the wait reads as a file."""
        self.f.herdr_settings(implementers=[self.agent(ALFA, status="idle")])
        self.start(1, "--to", ALFA, "--merge", "approved", "--body",
                   self.f.write("words.md", "> Merge it."))
        self.running(ALFA, BRAVO)
        real, clock, calls = subprocess.run, FakeClock(), []

        def run(command: list, *args: object, **options: object):
            calls.append((Path(command[0]).name, *command[1:3],
                          options["timeout"]))
            return real(command, *args, **options)

        with contextlib.chdir(self.f.repo), patch.dict(
                os.environ, self.f.env, clear=True):
            repository = load_initialized_repository(self.f.repo)
            with patch.object(inbox, "time", clock), patch.object(
                    subprocess, "run", run):
                inbox.wait_free(repository, 3)
        self.assertEqual(clock.now, 3)
        self.assertEqual(calls, [
            (*program, left) for left in (3, 1) for program in (
                ("git", "worktree", "list"), ("herdr", "session", "list"),
                ("herdr", "agent", "list"))])

    def test_a_time_that_no_clock_holds(self) -> None:
        self.f.herdr_settings(
            implementers=[self.agent(ALFA, status="idle")])
        clock = FakeClock()
        with patch.object(inbox, "time", clock):
            self.here("inbox", "--wait-free", "9" * 310)
        self.assertEqual(clock.now, 0)

    def test_a_name_that_becomes_wrong_while_it_waits(self) -> None:
        """An earlier name counts only while it owns an issue."""
        self.running()
        self.start(1, "--to", ALFA)
        self.configure("new")
        self.running("new-alfa")

        def on_sleep() -> None:
            if len(clock.sleeps) == 1:
                self.edit(1, implementer="new-bravo")

        clock = FakeClock(on_sleep)
        with patch.object(inbox, "time", clock):
            result = self.here(
                "inbox", "--wait-free", "3", "--implementer", ALFA,
                expected=1)
        self.assertEqual(clock.now, 3)
        self.assertIn(f"--implementer '{ALFA}' is no Implementer name",
                      result["error"])

    def test_the_value(self) -> None:
        for value in ("0", "-1", "1.5", "two", "", "01"):
            with self.subTest(value=value):
                result = self.f.run([
                    sys.executable, "-m", self.f.package, "inbox",
                    f"--wait-free={value}"])
                self.assertEqual(result.returncode, 2)
                self.assertIn("--wait-free", result.stderr)

    def test_with_the_name_of_one_it_still_waits_for_all(self) -> None:
        self.f.herdr_settings(implementers=[
            self.agent(ALFA, status="idle"), self.agent(BRAVO)])
        clock = FakeClock()
        with patch.object(inbox, "time", clock):
            result = self.here(
                "inbox", "--implementer", ALFA, "--wait-free", "4")
        self.assertEqual((clock.now, self.states(result)),
                         (4, {ALFA: ("idle", True)}))

    def test_a_wrong_name_is_refused_at_once(self) -> None:
        self.running(ALFA)
        clock = FakeClock()
        with patch.object(inbox, "time", clock):
            self.here("inbox", "--implementer", "planner", "--wait-free",
                      "60", expected=1)
        self.assertEqual(clock.now, 0)


class ReportTests(CoordinatorFixture, unittest.TestCase):
    def rows(self, expected: int = 0) -> list[tuple[str, str]]:
        return [(d["severity"], d["detail"]) for d in self.f.cli(
                    "doctor", expected=expected, cwd=self.f.repo,
                )["diagnostics"] if d["check"] == "Coordinator"]

    def test_the_row_of_doctor(self) -> None:
        f = self.f
        where = f"{NAME} in the Herdr session fixture"
        for name, agents, other, severity, detail in (
            ("runs", [self.one()], None, "pass", where),
            ("does not run", [], None, "warn", f"{NAME} does not run"),
            ("another repository", [self.one(cwd=str(f.root))], None,
             "warn", f"{NAME} does not run"),
            ("starting", [self.one(kind=None)], None, "warn",
             f"{where} is still starting"),
            ("no usable directory", [self.one(cwd=f"{f.repo}/absent/..")],
             None, "warn", f"{where} has no usable working directory"),
            ("another kind", [self.one(kind="codex")], None, "fail",
             f"{where} has the kind 'codex', not 'claude'"),
            ("two", [self.one()], {"implementers": [self.one()]}, "fail",
             f"2 agents have the name {NAME}, in the Herdr sessions fixture,"
             " other"),
            ("found beside a session that cannot be read", [self.one()],
             {"unreachable": True}, "pass", where),
            ("not found, and a session cannot be read", [],
             {"unreachable": True}, "fail",
             f"{NAME} was not found, and these Herdr sessions could not be"
             f" read: other ({UNREACHABLE})"),
        ):
            with self.subTest(name):
                self.forget_sessions()
                f.herdr_settings(implementers=[self.agent(ALFA), *agents])
                if other is not None:
                    f.herdr_session("other", **other)
                self.assertEqual(self.rows(int(severity == "fail")),
                                 [(severity, detail)])

    def test_the_row_stays_when_one_integration_fails(self) -> None:
        self.f.herdr_settings(implementers=[self.agent(ALFA), self.one()])
        for name in ("FAKE_HERDR_CLAUDE_INTEGRATION",
                     "FAKE_HERDR_INTEGRATION"):
            with self.subTest(name):
                self.f.env[name] = "outdated"
                self.assertEqual(self.rows(1), [
                    ("pass", f"{NAME} in the Herdr session fixture")])
                del self.f.env[name]

        # Both roles have the kind whose integration is not current.
        path = self.f.repo / ".agent-squad/config.json"
        config = json.loads(path.read_text())
        config["reviewer"]["kind"] = "codex"
        path.write_text(json.dumps(config))
        self.f.env["FAKE_HERDR_INTEGRATION"] = "outdated"
        self.assertEqual(self.rows(1), [
            ("pass", f"{NAME} in the Herdr session fixture")])

    def test_no_row_without_the_entry_or_without_herdr(self) -> None:
        self.f.herdr_settings(session_list_failure=True)
        self.assertEqual(self.rows(1), [])
        self.f.herdr_settings(session_list_failure=False)
        self.f.env["FAKE_HERDR_SCHEMA_MISSING"] = "agent.get"
        self.assertEqual(self.rows(1), [])
        del self.f.env["FAKE_HERDR_SCHEMA_MISSING"]
        self.f.herdr_settings(implementers=[self.agent(ALFA), self.one()])
        self.assertEqual(len(self.rows()), 1)
        self.entry()
        self.assertEqual(self.rows(), [])

    def test_init_leaves_the_entry_as_it_is(self) -> None:
        path = self.f.repo / ".agent-squad/config.json"
        before = path.read_bytes()
        result = self.f.cli(
            "init", "--implementer-account", "developer",
            "--reviewer-account", "reviewer", cwd=self.f.repo)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(result["differences"][NAME], {
            "configured": {"agent_name": NAME, "kind": "claude"},
            "default": None})


class AssignmentContract(CoordinatorFixture):
    """What holds on both forges."""

    def test_an_assignment_from_the_coordinators_pane(self) -> None:
        f = self.f
        words = ("> Work through the milestone v1.0.0 and merge when"
                 " approved.\n\nThe Coordinator chose this issue under these"
                 " words.")
        self.called_by(
            NAME, self.agent(ALFA, status="idle"), kind="claude")
        self.assertIn("is not an Implementer", f.cli(
            "implementer", "name", expected=1, cwd=f.repo)["error"])
        self.start(1, "--to", ALFA, "--merge", "approved", "--body",
                   f.write("words.md", words))
        self.assertEqual(self.prompts(0), [
            [ALFA, "/clear"], [ALFA, "$squad-implementer issue=1"]])
        self.called_by(ALFA, self.one())
        self.assertEqual(f.cli("implementer", "name", cwd=f.repo)[
            "implementer"], ALFA)
        view = f.cli("issue", "view", "--issue", "1", cwd=f.repo)
        self.assertEqual(
            (view["implementer"], view["coordinator"]), (ALFA, NAME))
        self.assertEqual(
            (view["start"]["merge"], view["start"]["text"]),
            ("approved", words))

    def test_the_name_in_both_reads(self) -> None:
        f = self.f
        self.start(1, "--to", ALFA)
        self.push(1)
        self.create(1)
        for entry, name in (
            ({"agent_name": NAME, "kind": "claude"}, NAME), ({}, None),
        ):
            self.entry(**entry)
            for command in (("issue", "view", "--issue", "1"),
                            ("status", "--pr", "1")):
                with self.subTest(command=command, name=name):
                    self.assertEqual(
                        f.cli(*command, cwd=f.repo)["coordinator"], name)
                    # Without the entry the plain output is as before.
                    plain = f.run([sys.executable, "-m", f.package, *command])
                    self.assertEqual(plain.returncode, 0, plain.stderr)
                    self.assertEqual(
                        '"coordinator"' in plain.stdout, name is not None)

    def deliver(self, number: int, *options: str) -> None:
        """Create, approve, and merge the pull request ``number`` of the
        started issue 4, which has a number that no pull request takes."""
        f = self.f
        f.worktree = self.root / "issue-4"
        (f.worktree / f"part-{number}.py").write_text("value = 1\n")
        f.git("add", ".", cwd=f.worktree)
        f.git("commit", "-qm", "test: add a part", cwd=f.worktree)
        f.git("push", "-q", "origin", "HEAD", cwd=f.worktree)
        self.assertEqual(f.cli(
            "pr", "create", "--as", "implementer", "--issue", "4", *options,
            "--report", f.report)["number"], number)
        pr = ("--pr", str(number))
        f.cli("review", "post", "--as", "reviewer", *pr,
              "--head", f.git("rev-parse", "HEAD", cwd=f.worktree),
              "--base", f.git("rev-parse", "HEAD^", cwd=f.worktree),
              "--verdict", "approved", "--summary", f.summary,
              "--verified-dispositions", f.verified,
              "--threads", f.write("threads.json", "[]"))
        f.cli("decision", "post", "--as", "implementer", *pr, "--finding",
              "none", "--merge-instruction", "record", "--body",
              f.write("merge.md", ""))
        f.cli("pr", "merge", "--as", "implementer", *pr, cwd=f.repo)
        if not options:
            # The fake does not link a pull request by itself.
            model = f.read_model()
            model["issues"]["4"]["linked_prs"] = [str(number)]
            f.save_model(model)

    def evidence(self) -> tuple[list[str], list[int]]:
        """The times of the starts of issue 4 that a comment shows, and the
        pull requests that the forge links to it. No inbox lists it."""
        def read(*command: str) -> dict:
            return self.f.cli(*command, cwd=self.f.repo)

        self.assertEqual(
            [e["issues"] for e in read("inbox")["implementers"]], [[]])
        return [
            c["created_at"]
            for c in read("issue", "view", "--issue", "4")["comments"]
            if c["agent_start"]
        ], [
            link["number"]
            for issue in read("issue", "list", "--state", "closed")["issues"]
            if issue["number"] == 4 for link in issue["closed_by"]]

    def merged(self, number: int, last: str) -> str:
        """When a merged pull request was created."""
        found = self.f.cli(
            "status", "--pr", str(number), cwd=self.f.repo)["pr"]
        self.assertTrue(found["merged"])
        self.assertEqual(found["evidence"]["body"].splitlines()[-1], last)
        return found["evidence"]["created_at"]

    def test_what_shows_the_merges_of_two_starts(self) -> None:
        """What section 6 of the skill relies on (REV-2 of #285): the times
        tell which start a pull request belongs to, and one that delivers a
        part of the issue is linked nowhere."""
        f = self.f
        for number in (1, 2):
            f.herdr_settings(implementers=[self.agent(ALFA, status="idle")])
            self.start(4, "--to", ALFA, "--merge", "approved", "--body",
                       f.write("words.md", f"> Do part {number}."),
                       branch=f"part-{number}")
            self.deliver(number, *(
                ("--partial", "--task", f.task) if number == 1 else ()))
            starts, links = self.evidence()
            self.assertEqual(
                (len(starts), links), (number, [2] if number == 2 else []))
        first, second = starts
        part, rest = self.merged(1, "Ref #4"), self.merged(2, "Closes #4")
        self.assertEqual(
            [first, part, second, rest],
            sorted({first, part, second, rest}))

    def test_what_shows_the_merge_of_a_direct_start(self) -> None:
        """No comment gives a time, so the link alone does not prove that the
        pull request belongs to this start; ``status`` confirms the rest."""
        self.called_by(ALFA, self.one())
        self.start(4)
        self.deliver(1)
        self.assertEqual(self.evidence(), ([], [1]))
        self.merged(1, "Closes #4")


class GitHubTests(AssignmentContract, unittest.TestCase):
    fixture = ForgeFixture


class ForgejoTests(AssignmentContract, unittest.TestCase):
    fixture = ForgejoFixture


if __name__ == "__main__":
    unittest.main()
