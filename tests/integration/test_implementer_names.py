"""The launch of an Implementer under a free name, the command that finds
the caller's own name, and the takeover of an issue (#254)."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from magi_squad import implementers, owners
from magi_squad.herdr import HerdrClient, HerdrCommandError
from magi_squad.initialization import (
    NAME_WORDS, load_initialized_repository,
)

from tests._support import FakeClock
from tests.integration.test_events import read_events
from tests.integration.test_implementers import (
    ALFA, BRAVO, Fixture, PREFIX,
)

NO_PROCESS = 1 << 30
UNREACHABLE = (
    "herdr agent list failed (unreachable): fixture Herdr is unreachable")
CANNOT_SHOW = "cannot show which Herdr pane is the caller's"


class CallerFixture(Fixture):
    """A caller in the pane ``own`` of the session ``fixture``."""

    def without_ps(self) -> None:
        """Let the process table be out of reach, as in a sandbox."""
        path = self.f.root / "no-ps"
        path.mkdir()
        (path / "ps").write_text(
            "#!/bin/sh\necho 'ps: Operation not permitted' >&2\nexit 1\n")
        (path / "ps").chmod(0o755)
        self.f.env["PATH"] = f"{path}:{self.f.env['PATH']}"

    def settings(self, session: str | None = None, **values: object) -> None:
        if session is None:
            self.f.herdr_settings(**values)
        else:
            self.f.herdr_session(session, **values)

    def malformed(self) -> list[dict]:
        """The settings of sessions whose listing holds an entry that could
        hide the owner of an issue (REV-4 of PR #269)."""
        shown = {"name": "planner", "agent": "codex", "cwd": str(self.f.root),
                 "agent_status": "idle", "pane_id": "p1"}
        return [
            {"agent_list": [shown], "agent_list_not_utf8": True},
            *({"agent_list": [shown, {**shown, **values}]} for values in (
                {"name": "other"}, {"pane_id": "p2"},
                *({"pane_id": "p2", "name": "other", **value} for value in (
                    {"name": ""}, {"name": "a\0b"}, {"agent": ""},
                    {"agent_status": "resting"},
                    {"agent_status": ["idle"]})),
            )),
        ]

    def forget_sessions(self) -> None:
        model = self.f.herdr_model()
        model["sessions"] = {}
        self.f.save_herdr(model)


class LaunchTests(CallerFixture, unittest.TestCase):
    """#254 part 4. The helper holds the standard error of the command, a
    pipe here, so ``launch`` returns once the helper has ended, and what it
    wrote to the pane stands behind the command's own output."""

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
        """What the command prints, and what stands on standard error."""
        result = self.f.run(
            [sys.executable, "-m", self.f.package, "implementer", "launch",
             *options], cwd=cwd or self.f.repo)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout, result.stderr

    def starts(self) -> list[list[str]]:
        """Each start that was tried, and the agents that are left."""
        return [c[2:] for c in self.herdr_calls()
                if c[:2] == ["agent", "start"] and "--help" not in c]

    def started(self) -> list[str]:
        return [a["name"] for a in self.f.herdr_model()["agents"]]

    def again(self) -> None:
        """Forget the agents and calls of the launch before."""
        model = self.f.herdr_model()
        model.update(agents=[], calls=[])
        for key in ("taken_names", "start_busy", "start_failure",
                    "start_state", "start_not_ready"):
            model["settings"].pop(key, None)
        self.f.save_herdr(model)

    def refused(self, says: str, *options: str,
                cwd: Path | None = None) -> None:
        output, error = self.launch(*options, expected=1, cwd=cwd)
        self.assertEqual(output, "")
        self.assertIn(says, error)
        self.assertEqual(len(error.splitlines()), 1, error)
        self.assertEqual((self.starts(), self.started()), ([], []))

    def test_the_checks_come_in_their_order(self) -> None:
        """Every check would fail; each is mended after its refusal."""
        f = self.f
        f.git("worktree", "add", "-q", "--detach", str(f.root / "linked"))
        f.env.pop("HERDR_PANE_ID")
        f.herdr_settings(agent_list_failure="fixture listing failed")
        f.herdr_session("other", implementers=[self.agent(BRAVO)])
        self.refused(
            f"works only in the primary checkout, {f.repo}, not in the"
            f" linked worktree {f.root / 'linked'}", "--kind", "claude",
            cwd=f.root / "linked")
        self.refused("--kind 'claude' is not implementer.kind of the"
                     " configuration, 'codex'", "--kind", "claude")
        self.refused("runs in a Herdr pane, where HERDR_SOCKET_PATH and"
                     " HERDR_PANE_ID are set", "--kind", "codex")
        f.env["HERDR_PANE_ID"] = "own"
        self.refused(
            f"Implementer {BRAVO!r} of this repository is working in another"
            " Herdr session, other; all Implementers run in one session")
        self.forget_sessions()
        self.refused(
            "the agents of the Herdr session fixture cannot be listed: herdr"
            " agent list failed (list_failed): fixture listing failed")
        model = f.herdr_model()
        del model["settings"]["agent_list_failure"]
        f.save_herdr(model)
        pool = [f"{PREFIX}-{word}" for word in NAME_WORDS]
        self.running(*pool)
        self.refused("no Implementer name is free")
        self.running(PREFIX, *pool[:-1])
        self.launch("--kind", "codex")
        self.assertEqual(self.started(), [f"{PREFIX}-zulu"])

    def test_the_pane_must_be_the_callers_own(self) -> None:
        f = self.f
        f.herdr_session("stopped", running=False)
        f.herdr_settings(shells={
            "own": os.getpid(), "other": NO_PROCESS, "null": None})
        cannot = "cannot show that this command runs in the pane"
        for name, changed, says in (
            ("no socket", {"HERDR_SOCKET_PATH": None},
             "runs in a Herdr pane"),
            ("no pane", {"HERDR_PANE_ID": None}, "runs in a Herdr pane"),
            ("empty", {"HERDR_PANE_ID": ""}, "runs in a Herdr pane"),
            ("no session", {"HERDR_SOCKET_PATH": f.herdr_socket("absent")},
             "HERDR_SOCKET_PATH names no running Herdr session"),
            ("stopped", {"HERDR_SOCKET_PATH": f.herdr_socket("stopped")},
             "HERDR_SOCKET_PATH names no running Herdr session"),
            ("another pane", {"HERDR_PANE_ID": "other"},
             f"{cannot} other of the Herdr session fixture, which"
             " HERDR_PANE_ID names: the pane's shell is not among the parent"
             " processes of this command"),
            ("null", {"HERDR_PANE_ID": "null"},
             "Herdr reports no shell process for the pane"),
            ("unknown pane", {"HERDR_PANE_ID": "absent"}, "pane_not_found"),
        ):
            with self.subTest(name):
                before = dict(f.env)
                for key, value in changed.items():
                    f.env.pop(key)
                    if value is not None:
                        f.env[key] = value
                self.refused(says)
                f.env.clear()
                f.env.update(before)
        self.without_ps()
        self.refused("the parent processes of this command cannot be read:"
                     " ps: Operation not permitted")

    def test_another_session(self) -> None:
        f = self.f
        elsewhere = str(f.root)
        for name, agent, says in (
            ("runs", self.agent(ALFA), "is working in another Herdr session"),
            ("bare prefix", self.agent(PREFIX, status="idle"),
             "is idle in another Herdr session"),
            ("blocked", self.agent(ALFA, status="blocked"),
             "is blocked in another Herdr session"),
            ("starting", self.agent(ALFA, kind=None),
             "is starting in another Herdr session"),
            ("another spelling", self.agent(ALFA, cwd=self.alias()),
             "is working in another Herdr session"),
            ("no usable directory",
             self.agent(ALFA, cwd=f"{f.repo}/absent/.."), None),
            ("starting under another name",
             self.agent("planner", kind=None), None),
            ("another name", self.agent("planner"), None),
            ("another kind", self.agent(ALFA, kind="claude"), None),
            ("another repository", self.agent(ALFA, cwd=elsewhere), None),
            ("starting in another repository",
             self.agent(ALFA, cwd=elsewhere, kind=None), None),
        ):
            with self.subTest(name):
                self.again()
                f.herdr_session("other", implementers=[agent])
                if says is not None:
                    self.refused(says)
                    continue
                output, error = self.launch("--json")
                self.assertEqual((json.loads(output), error), ({
                    "session": "fixture", "pane": "own", "kind": "codex",
                    "unread_sessions": []}, ""))
                self.assertEqual(self.started(), [ALFA])

    def test_a_session_that_cannot_be_read_stops_nothing(self) -> None:
        self.f.herdr_session("other", unreachable=True)
        output, error = self.launch("--json")
        self.assertEqual((json.loads(output), error), ({
            "session": "fixture", "pane": "own", "kind": "codex",
            "unread_sessions": ["other"]}, ""))
        self.assertEqual(self.started(), [ALFA])
        self.again()
        self.assertEqual(self.launch(), (
            "The Implementer starts in this pane, own of the Herdr session"
            " fixture, with the kind codex.\n"
            "The Herdr session other could not be read.\n", ""))

    def test_the_first_free_name(self) -> None:
        f = self.f
        third = f"{PREFIX}-charlie"
        for name, prepare, tried in (
            ("nothing is taken", lambda: self.running(), [ALFA]),
            ("the bare prefix runs", lambda: self.running(PREFIX), [ALFA]),
            ("a live agent", lambda: self.running(ALFA), [BRAVO]),
            ("a live agent of another repository",
             lambda: f.herdr_settings(implementers=[
                 self.agent(ALFA, cwd=str(f.root), kind="claude")]),
             [BRAVO]),
            ("a starting agent", lambda: f.herdr_settings(implementers=[
                self.agent(ALFA, kind=None)]), [BRAVO]),
            ("a later name", lambda: self.running(BRAVO), [ALFA]),
            # Another launch took it after the listing.
            ("taken since", lambda: f.herdr_settings(
                taken_names=[ALFA, BRAVO]), [ALFA, BRAVO, third]),
            ("a busy pane", lambda: f.herdr_settings(start_busy=2),
             [ALFA, ALFA, ALFA]),
            ("an unfinished issue",
             lambda: self.start(1, "--to", ALFA), [BRAVO]),
            ("and a live agent", lambda: self.running(BRAVO), [third]),
            ("the record is not valid",
             lambda: self.edit(1, "branch"), [ALFA]),
            ("version 1", lambda: self.edit(
                1, "implementer", schema_version=1, branch="issue-1", pr=1),
             [ALFA]),
        ):
            with self.subTest(name):
                self.again()
                self.running()
                prepare()
                self.assertEqual(self.launch()[1], "")
                self.assertEqual(self.starts(), [
                    [n, "--kind", "codex", "--pane", "own"] for n in tried])
                self.assertEqual(self.started(), tried[-1:])
        self.again()
        self.configure("dev")
        self.running()
        self.launch()
        self.assertEqual(self.started(), ["dev-alfa"])

    def test_the_arguments_of_the_agent_stay_as_they_are(self) -> None:
        for options, given in (
            ((), None),
            (("--",), None),
            (("--", "--model", "a b", ""), ["--model", "a b", ""]),
            (("--kind", "codex", "--", "--json", "-h", "--kind", "x"),
             ["--json", "-h", "--kind", "x"]),
            (("--", "--", "one", "--", "$HOME; true"),
             ["--", "one", "--", "$HOME; true"]),
        ):
            with self.subTest(options=options):
                self.again()
                output, error = self.launch(*options)
                self.assertTrue(output.startswith("The Implementer starts"))
                self.assertEqual(error, "")
                self.assertEqual(self.starts(), [
                    [ALFA, "--kind", "codex", "--pane", "own"]
                    + ([] if given is None else ["--", *given])])
        # Without the separator nothing reaches the agent.
        self.again()
        for stray in ("one", "--model"):
            output, error = self.launch(stray, expected=2)
            self.assertIn(stray, error)
        self.assertEqual(self.starts(), [])

    def test_a_start_that_fails_prints_one_line(self) -> None:
        f = self.f
        for name, settings, says, left in (
            ("fails", {"start_failure": True},
             "herdr agent start failed (agent_start_failed): fixture agent"
             " exited during startup", []),
            # The agent has its name and waits in the pane for an answer.
            ("not ready", {"start_not_ready": True}, None, [ALFA]),
            ("timeout", {"start_state": "working"},
             "herdr agent start failed (timeout): timed out waiting for"
             " agent startup; if the program still runs in this pane, it has"
             " no name: exit it and launch again", [None]),
            ("every name was taken", {"taken_names": [
                f"{PREFIX}-{word}" for word in NAME_WORDS]},
             "no Implementer name is free: a live agent of this Herdr"
             " session has it, or an unfinished issue is owned under it",
             []),
        ):
            with self.subTest(name):
                self.again()
                f.herdr_settings(**settings)
                store = Path(f.env["XDG_STATE_HOME"]) / "agent-squad/events"
                events = len(read_events(store))
                output, error = self.launch()
                self.assertTrue(output.startswith("The Implementer starts"))
                self.assertEqual(error, "" if says is None else (
                    "\nmagi-squad: the Implementer did not start:"
                    f" {says}\n"))
                self.assertEqual(self.started(), left)
                # The command's own event, and none of the helper.
                found = read_events(store)[events:]
                self.assertEqual(
                    [(e["group"], e["command"], e["exit_code"])
                     for e in found], [("implementer", "launch", 0)])

    def test_the_command_ends_before_its_helper(self) -> None:
        """The pane stays busy: the helper gives up after 5 seconds, long
        after the command that left it."""
        self.f.herdr_settings(start_busy=1 << 30)
        pane = self.f.root / "pane.txt"
        with open(pane, "w") as stream:
            began = time.monotonic()
            result = subprocess.run(
                [sys.executable, "-m", self.f.package, "implementer",
                 "launch", "--json"], cwd=self.f.repo, env=self.f.env,
                stdout=subprocess.PIPE, stderr=stream, shell=False,
                timeout=60)
            ended = time.monotonic()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["pane"], "own")
        self.assertEqual(pane.read_text(), "")
        while pane.read_text().count("\n") < 2:
            self.assertLess(time.monotonic() - ended, 60)
            time.sleep(0.05)
        self.assertGreater(time.monotonic() - began, 5)
        self.assertIn("(agent_pane_busy): fixture shell is still starting",
                      pane.read_text())
        starts = self.starts()
        self.assertGreater(len(starts), 1)
        self.assertEqual({start[0] for start in starts}, {ALFA})

    def tried(self, answer: object) -> list[str]:
        """The names that the helper tries when Herdr gives ``answer``, a
        function of the number of the try: an error code, or null."""
        names = []

        def start_agent(client: HerdrClient, name: str,
                        *args: object, **options: object) -> None:
            names.append(name)
            code = answer(len(names))
            if code is not None:
                raise HerdrCommandError(code, code)

        with patch.dict(os.environ, self.f.env, clear=True), \
                patch.object(HerdrClient, "start_agent", start_agent):
            repository = load_initialized_repository(self.f.repo)
            client = HerdrClient(self.f.repo, repository=repository)
            session = client.sessions()[0]
            implementers.start_first_free(
                repository, client, session, "own", ())
        return names

    def test_a_name_that_an_issue_gets_meanwhile(self) -> None:
        """REV-10 of PR #269: the records are read again for each try."""
        def first_try(number: int, code: str, issue: int, to: str) -> object:
            if number == 1:
                self.start(issue, "--to", to)
                return code
            return None

        third = f"{PREFIX}-charlie"
        for issue, code, to, names in (
            (1, "agent_name_taken", BRAVO, [ALFA, third]),
            # BRAVO owns issue 1 now, so ALFA is followed by the third name.
            (2, "agent_pane_busy", ALFA, [ALFA, third]),
        ):
            with self.subTest(code):
                self.assertEqual(self.tried(
                    lambda number: first_try(number, code, issue, to)), names)

    def test_the_time_for_a_busy_pane_begins_with_the_first_try(self) -> None:
        """REV-5 of PR #269: neither a slow listing nor a slow first look
        at the unfinished issues uses it up."""
        clock = [0.0]
        waits = []

        def slow(function: object) -> object:
            def once(*args: object) -> object:
                if function not in waits:
                    waits.append(function)
                    clock[0] += 6
                return function(*args)
            return once

        def sleep(seconds: float) -> None:
            clock[0] += max(seconds, 0.01)

        with patch.multiple(
                implementers, agents_of=slow(implementers.agents_of),
                owned_issues=slow(implementers.owned_issues),
                time=SimpleNamespace(
                    monotonic=lambda: clock[0], sleep=sleep)):
            self.assertEqual(self.tried(
                lambda number: "agent_pane_busy" if number < 4 else None),
                [ALFA] * 4)
            clock[0] = 0
            waits.clear()
            with self.assertRaises(HerdrCommandError):
                self.tried(lambda number: "agent_pane_busy")
        self.assertAlmostEqual(clock[0], 17, delta=0.2)

    def test_no_try_after_the_time_for_a_busy_pane(self) -> None:
        """REV-16 of PR #269: the look at the unfinished issues before a
        further try can use the time up. After a name that is taken there is
        no such limit."""
        owned = implementers.owned_issues
        for code, names in (("agent_pane_busy", None),
                            ("agent_name_taken", [ALFA, BRAVO])):
            clock, looks, tries = FakeClock(), [], []

            def slow(*args: object) -> object:
                looks.append(args)
                clock.now += 8 * (len(looks) == 2)
                return owned(*args)

            def answer(number: int) -> str | None:
                tries.append(number)
                return code if number == 1 else None

            with self.subTest(code), patch.multiple(
                    implementers, owned_issues=slow, time=clock):
                if names is None:
                    with self.assertRaises(HerdrCommandError) as caught:
                        self.tried(answer)
                    self.assertEqual(
                        (caught.exception.code, tries), (code, [1]))
                else:
                    self.assertEqual(self.tried(answer), names)

    def test_the_helper_finds_what_the_command_found(self) -> None:
        """REV-8 of PR #269: a relative PATH, below the primary checkout."""
        below = self.f.repo / "below"
        below.mkdir()
        self.f.env["PATH"] = os.pathsep.join(
            os.path.relpath(entry, below)
            for entry in self.f.env["PATH"].split(os.pathsep) if entry)
        output, error = self.launch(cwd=below)
        self.assertTrue(output.startswith("The Implementer starts"))
        self.assertEqual((error, self.started()), ("", [ALFA]))

    def test_the_help_says_what_the_exit_code_covers(self) -> None:
        output = " ".join(self.launch("--help")[0].split())
        self.assertIn("[--kind KIND] [--json] [-- AGENT_ARGUMENT ...]",
                      output)
        self.assertIn("Only the Developer runs it. The exit code covers the"
                      " checks before the start only", output)


class OwnNameTests(CallerFixture, unittest.TestCase):
    """#254 part 5."""

    def name(self, expected: int = 0) -> dict:
        return self.f.cli(
            "implementer", "name", expected=expected, cwd=self.f.repo)

    def plain(self) -> str:
        result = self.f.run([sys.executable, "-m", self.f.package,
                             "implementer", "name"])
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def test_no_inherited_variable_decides(self) -> None:
        self.called_by(ALFA, self.agent(BRAVO, pane="other"))
        self.f.herdr_settings(
            shells={"own": os.getpid(), "other": NO_PROCESS})
        self.f.herdr_session("twin")
        expected = {"implementer": ALFA, "session": "fixture",
                    "pane": "own", "own_unfinished": [],
                    "left_unfinished": []}
        for session, pane in (
            (None, None), ("fixture", "own"), ("fixture", "other"),
            ("twin", "own"), ("absent", "absent"),
        ):
            with self.subTest(session=session, pane=pane):
                self.f.inherit_herdr(session)
                self.f.env.pop("HERDR_PANE_ID", None)
                if pane is not None:
                    self.f.env["HERDR_PANE_ID"] = pane
                self.assertEqual(self.name(), expected)
        self.assertEqual(self.plain(), f"{ALFA}\n")
        # From a linked worktree too, unlike the launch.
        self.start(1, "--to", ALFA)
        worktree = self.root / "issue-1"
        self.assertEqual(
            self.f.cli("implementer", "name", cwd=worktree),
            expected | {"own_unfinished": [
                {"issue": 1, "pr": None, "worktree": str(worktree)}]})

    def test_the_nearest_shell_counts(self) -> None:
        """A session that was started in a pane of another one."""
        inner = (
            "import json, os, subprocess, sys\n"
            "path = os.environ['FAKE_HERDR_MODEL']\n"
            "model = json.load(open(path))\n"
            "settings = model['sessions']['inner']['settings']\n"
            "settings['shells'] = {'own': os.getpid()}\n"
            "with open(path, 'w') as stream:\n"
            "    json.dump(model, stream)\n"
            "sys.exit(subprocess.run(sys.argv[1:]).returncode)\n"
        )
        self.called_by(ALFA)
        self.f.herdr_session(
            "inner", implementers=[self.agent(BRAVO, pane="own")])
        command = [sys.executable, "-m", self.f.package, "implementer",
                   "name", "--json"]
        result = self.f.run([sys.executable, "-c", inner, *command])
        self.assertEqual(result.returncode, 0, result.stderr)
        found = json.loads(result.stdout)
        self.assertEqual((found["implementer"], found["session"]),
                         (BRAVO, "inner"))
        # That process has ended, so only the outer pane fits now.
        self.assertEqual(self.name()["implementer"], ALFA)

    def test_each_refusal_says_why(self) -> None:
        f = self.f
        launch = ("; the Developer starts an Implementer with magi-squad"
                  " implementer launch")
        where = "the agent in pane own of session fixture"
        for name, agent, says in (
            ("no name", self.agent(None), f"{where} has no name{launch}"),
            ("another name", self.agent("planner"),
             f"{where}, 'planner', is not an Implementer that runs: its name"
             f" is neither {PREFIX!r} nor one of {ALFA} to {PREFIX}-zulu"
             f"{launch}"),
            ("another kind", self.agent(ALFA, kind="claude"),
             f"{where}, {ALFA!r}, is not an Implementer that runs: it has"
             f" the kind 'claude', not 'codex'{launch}"),
            ("starting", self.agent(ALFA, kind=None),
             f"{where}, {ALFA!r}, is not an Implementer that runs: it is"
             f" still starting{launch}"),
            ("another repository", self.agent(ALFA, cwd=str(f.root)),
             f"{where}, {ALFA!r}, is not an Implementer that runs: it does"
             f" not work in {f.repo}{launch}"),
            *(("no directory", self.agent(ALFA, cwd=f"{f.repo}/absent{end}"),
               f"{where}, {ALFA!r}, is not an Implementer that runs: Herdr"
               f" reports no usable working directory for it{launch}")
              for end in ("", "/..")),
        ):
            with self.subTest(name):
                f.herdr_settings(implementers=[{**agent, "pane": "own"}],
                                 shells={"own": os.getpid()})
                self.assertEqual(self.name(1)["error"], f"error: {says}")
        self.running(ALFA, BRAVO)
        f.herdr_settings(shells={
            f"{ALFA}-pane": NO_PROCESS, f"{BRAVO}-pane": None})
        f.herdr_session("other", unreachable=True)
        error = self.name(1)["error"]
        self.assertTrue(error.startswith(
            f"error: {CANNOT_SHOW}: no agent's pane has a shell among the"
            " parent processes of this command; could not be read: session"
            f" other ({UNREACHABLE}), pane {BRAVO}-pane of session fixture"),
            error)
        self.without_ps()
        self.assertIn("the parent processes of this command cannot be read:"
                      " ps: Operation not permitted", self.name(1)["error"])

    def test_what_others_left_unfinished(self) -> None:
        f = self.f
        entries = []
        for issue, owner in ((1, BRAVO), (2, ALFA), (3, PREFIX)):
            self.start(issue, "--to", owner)
            entries.append({
                "issue": issue, "pr": None, "implementer": owner,
                "worktree": str(self.root / f"issue-{issue}")})
        self.push(3)
        self.create(3)
        self.version_1(3)
        entries[2]["pr"] = 1
        bravo, prefix = entries[0], entries[2]
        elsewhere = str(f.root)
        for name, others, left in (
            ("both gone", (), [bravo, prefix]),
            ("one runs", (self.agent(BRAVO),), [prefix]),
            ("another kind", (self.agent(BRAVO, kind="claude"),), [prefix]),
            ("starting", (self.agent(PREFIX, kind=None),), [bravo]),
            ("blocked", (self.agent(PREFIX, status="blocked"),), [bravo]),
            ("another repository", (self.agent(BRAVO, cwd=elsewhere),),
             [bravo, prefix]),
            ("no directory", (self.agent(BRAVO, cwd=None),), None),
            *((cwd, (self.agent(BRAVO, cwd=cwd),), None)
              for cwd in self.unusable()),
            ("another spelling", (self.agent(BRAVO, cwd=self.alias()),),
             [prefix]),
            # That of an agent without an owner's name does not matter.
            ("no directory of a stranger", (
                self.agent("planner", cwd=None), self.agent(None, cwd=None)),
             [bravo, prefix]),
        ):
            with self.subTest(name):
                self.called_by(ALFA, *others)
                self.assertEqual(self.name()["left_unfinished"], left)
        self.called_by(ALFA)
        self.assertEqual(self.plain(), (
            f"{ALFA}\n"
            f"Issue #2 is unfinished and yours: no PR,"
            f" {self.root / 'issue-2'}\n"
            f"Issue #1 is unfinished and its owner {BRAVO} is gone: no PR,"
            f" {self.root / 'issue-1'}\n"
            f"Issue #3 is unfinished and its owner {PREFIX} is gone: PR #1,"
            f" {self.root / 'issue-3'}\n"))
        # In any running session.
        f.herdr_session("other", implementers=[self.agent(BRAVO)])
        self.assertEqual(self.name()["left_unfinished"], [prefix])
        # An owner that comes after the listing has not gone.
        self.forget_sessions()
        caller = HerdrClient.caller

        def found_then_taken(client: HerdrClient) -> tuple:
            found = caller(client)
            self.reassign(1, f"{PREFIX}-charlie")
            return found

        with patch.object(HerdrClient, "caller", found_then_taken):
            self.assertEqual(self.here("implementer", "name")[
                "left_unfinished"], [bravo, prefix])
        self.reassign(1, BRAVO)
        self.called_by(ALFA)
        for settings in (*self.malformed(), {"unreachable": True}):
            with self.subTest(settings=settings):
                f.herdr_session("other", **settings)
                self.assertEqual(self.name(), {
                    "implementer": ALFA, "session": "fixture", "pane": "own",
                    "own_unfinished": [{
                        "issue": 2, "pr": None,
                        "worktree": str(self.root / "issue-2")}],
                    "left_unfinished": None})
        self.assertEqual(self.plain(), (
            f"{ALFA}\nIssue #2 is unfinished and yours: no PR,"
            f" {self.root / 'issue-2'}\n"
            "Unfinished issues whose owner is gone are not known,"
            " because a Herdr session or an agent's working directory could"
            " not be read.\n"))


class TakeoverTests(CallerFixture, unittest.TestCase):
    """#254 part 6: the two commands without ``--to``."""

    def refused(self, issue: int, expected: int, *says: str) -> None:
        before = self.everything()
        error = self.reassign(issue, expected=expected)["error"]
        for text in says:
            self.assertIn(text, error)
        self.assertNotIn("--to", error)
        self.assertEqual(self.everything(), before)

    def unrecorded(self, issue: int) -> None:
        """A started issue without a record, as Git alone makes it."""
        self.f.git("worktree", "add", "-q", "-b", f"issue-{issue}",
                   str(self.root / f"issue-{issue}"))

    def test_start_acts_for_the_caller(self) -> None:
        self.called_by(BRAVO, self.agent(ALFA))
        self.assertEqual(self.start(1)["implementer"], BRAVO)
        self.assertEqual(self.read(1)["implementer"], BRAVO)
        # Its own unfinished issue, not one of another Implementer.
        self.assertIn(f"{BRAVO!r} owns unfinished issues",
                      self.start(2, expected=4)["error"])
        self.called_by(ALFA, self.agent(BRAVO))
        self.assertEqual(self.start(2)["implementer"], ALFA)

    def test_without_a_name_nothing_is_asked_of_the_forge(self) -> None:
        f = self.f
        self.start(1, "--to", BRAVO)
        for name, agent, shell, says, names_to in (
            ("no pane fits", self.agent(ALFA), NO_PROCESS, CANNOT_SHOW,
             True),
            ("no agent", None, os.getpid(), CANNOT_SHOW, True),
            ("no name", self.agent(None), os.getpid(), "has no name",
             False),
            ("no Implementer", self.agent("planner"), os.getpid(),
             "is not an Implementer that runs", False),
        ):
            for command in (self.start, self.reassign):
                with self.subTest(name, command=command.__name__):
                    f.herdr_settings(
                        implementers=[] if agent is None else [
                            {**agent, "pane": "own"}],
                        shells={"own": shell})
                    calls = len(f.read_model()["calls"])
                    before = self.everything()
                    error = command(
                        2 if command == self.start else 1,
                        expected=1)["error"]
                    self.assertIn(says, error)
                    self.assertEqual(error.endswith(
                        "; --to takes the name that the Developer gives"),
                        names_to)
                    self.assertEqual("--to" in error, names_to)
                    self.assertEqual(self.everything(), before)
                    self.assertEqual(len(f.read_model()["calls"]), calls)

    def test_an_issue_whose_owner_is_gone(self) -> None:
        f = self.f
        self.start(1, "--to", BRAVO)
        original = self.read(1)
        result = {
            "issue": 1, "implementer": ALFA, "previous": BRAVO,
            "changed": True, "pr": None, "other_unfinished": [],
            "worktree": str(self.root / "issue-1")}
        for name, others in (
            ("no agent", ()),
            ("another repository", (self.agent(BRAVO, cwd=str(f.root)),)),
            ("others", (self.agent(None), self.agent("planner"),
                        self.agent(PREFIX))),
        ):
            with self.subTest(name):
                self.record(1).write_text(json.dumps(original))
                self.called_by(ALFA, *others)
                calls = len(f.read_model()["calls"])
                self.assertEqual(self.reassign(1), result)
                self.assertEqual(self.read(1),
                                 {**original, "implementer": ALFA})
                self.assertEqual(len(f.read_model()["calls"]), calls)
        # Its own issue: no change, also when a session cannot be read.
        self.called_by(ALFA)
        f.herdr_session("other", unreachable=True)
        before = self.record(1).stat()
        self.assertEqual(self.reassign(1), {
            **result, "previous": ALFA, "changed": False})
        self.assertEqual(self.record(1).stat(), before)
        self.forget_sessions()
        # Neither version 1 nor a missing record holds a name.
        self.edit(1, "implementer", schema_version=1, pr=7)
        self.assertEqual(self.reassign(1),
                         {**result, "previous": None, "pr": 7})
        self.unrecorded(2)
        self.assertEqual(self.reassign(2), {
            **result, "issue": 2, "previous": None,
            "worktree": str(self.root / "issue-2"),
            "other_unfinished": [{
                "issue": 1, "pr": 7, "worktree": result["worktree"]}]})
        self.assertEqual(self.read(2), {
            **original, "issue": 2, "branch": "issue-2", "implementer": ALFA,
            "path": str(self.root / "issue-2")})

    def test_an_owner_that_is_not_gone(self) -> None:
        f = self.f
        self.start(1, "--to", BRAVO)
        self.unrecorded(2)
        for issue, owner in ((1, BRAVO), (2, PREFIX)):
            for name, values, state in (
                ("runs", {}, "working"),
                ("idle", {"status": "idle"}, "idle"),
                ("blocked", {"status": "blocked"}, "blocked"),
                ("starting", {"kind": None}, "starting"),
                ("another kind", {"kind": "claude"}, "working"),
                ("another spelling", {"cwd": self.alias()}, "working"),
            ):
                agent = self.agent(owner, **values)
                says = (f"issue #{issue} belongs to {owner!r}, which is not"
                        " gone: its agent in the Herdr session %s is"
                        f" {state}")
                with self.subTest(name, owner=owner):
                    self.called_by(ALFA, agent)
                    self.refused(issue, 4, says % "fixture")
                with self.subTest(name, owner=owner, session="other"):
                    self.called_by(ALFA)
                    # What shows the owner decides before what is unread.
                    f.herdr_session("gone", unreachable=True)
                    f.herdr_session("other", implementers=[agent])
                    self.refused(issue, 4, says % "other")
                    self.forget_sessions()
        # The version 1 record belongs to the bare prefix as well.
        self.edit(1, "implementer", schema_version=1, pr=7)
        self.called_by(ALFA, self.agent(PREFIX))
        self.refused(1, 4, f"belongs to {PREFIX!r}")

    def test_an_owner_that_cannot_be_read(self) -> None:
        self.start(1, "--to", BRAVO)
        cannot = (f"cannot tell whether {BRAVO!r}, the owner of issue #1, is"
                  " gone; could not be read: ")
        for cwd in (None, "relative", "", *self.unusable()):
            with self.subTest(cwd=cwd):
                self.called_by(ALFA, self.agent(BRAVO, cwd=cwd))
                self.refused(1, 1, cannot + "the working directory of its"
                             " agent in session fixture")
        self.called_by(ALFA)
        self.f.herdr_session("other", unreachable=True)
        self.refused(1, 1, f"{cannot}session other ({UNREACHABLE})")
        for settings in self.malformed():
            with self.subTest(settings=settings):
                self.f.herdr_session("other", **settings)
                self.refused(1, 1, f"{cannot}session other (")
        # A record that is not valid is no missing one.
        self.forget_sessions()
        self.edit(1, "branch")
        self.refused(1, 3, "record is not valid", str(self.record(1)))

    def test_of_two_takeovers_one_succeeds(self) -> None:
        """The second runs completely within the first, in either order of
        the two agents: once the first has listed the agents, among which
        the second is not yet (REV-1 of PR #269), or between the check and
        the write."""
        charlie = f"{PREFIX}-charlie"
        self.start(1, "--to", BRAVO)
        self.unrecorded(2)
        original = self.read(1)
        won = []

        def overtaken(function: object) -> object:
            def then_overtaken(*args: object) -> object:
                result = function(*args)
                self.called_by(second)
                won.append(self.reassign(issue))
                return result
            return then_overtaken

        for place, name in (
            (HerdrClient, "caller"), (owners, "refuse_present_owner"),
        ):
            for issue, owner, first, second in (
                (1, BRAVO, ALFA, charlie), (1, BRAVO, charlie, ALFA),
                (2, PREFIX, ALFA, charlie), (2, PREFIX, charlie, ALFA),
            ):
                with self.subTest(after=name, issue=issue, first=first):
                    if issue == 1:
                        self.record(1).write_text(json.dumps(original))
                    else:
                        self.record(2).unlink(missing_ok=True)
                    self.called_by(first)
                    won.clear()
                    with patch.object(
                            place, name, overtaken(getattr(place, name))):
                        error = self.here(
                            "issue", "reassign", "--as", "implementer",
                            "--issue", str(issue), expected=4)["error"]
                    self.assertEqual(
                        error,
                        f"error: the ownership record of issue #{issue}"
                        " changed while this command checked its owner"
                        f" {owner!r}: the owner is {second!r} now; nothing"
                        " was changed")
                    self.assertEqual(len(won), 1)
                    self.assertEqual(self.read(issue)["implementer"], second)

    def test_an_issue_that_cannot_be_taken_over(self) -> None:
        """The caller is found first, and then what is wrong with the
        issue."""
        says = f"no worktree is registered at {self.root / 'issue-3'}"
        self.called_by(None)
        self.refused(3, 1, "has no name")
        self.called_by(ALFA)
        self.refused(3, 1, says)

    def test_a_name_that_the_developer_gives(self) -> None:
        """``--to`` asks neither who calls nor whether the owner runs."""
        self.f.herdr_settings(agent_list_failure="unused")
        herdr = len(self.herdr_calls())
        self.assertEqual(self.start(1, "--to", BRAVO)["implementer"], BRAVO)
        self.assertEqual(self.reassign(1, PREFIX)["previous"], BRAVO)
        self.assertEqual(self.reassign(1, ALFA)["previous"], PREFIX)
        for name in ("planner", "alfa", f"{PREFIX}-", f"{PREFIX}-able", ""):
            for command, issue in ((self.start, 2), (self.reassign, 1)):
                with self.subTest(name=name, command=command.__name__):
                    arguments = ("--to", name) if issue == 2 else (name,)
                    before = self.everything()
                    self.assertIn(
                        f"--to {name!r} is no Implementer name",
                        command(issue, *arguments, expected=1)["error"])
                    self.assertEqual(self.everything(), before)
        self.assertEqual(len(self.herdr_calls()), herdr)


class ConfigurationTests(CallerFixture, unittest.TestCase):
    def test_the_prefix(self) -> None:
        """#254 part 1, through a command that reads the configuration."""
        path = self.f.repo / ".agent-squad/config.json"
        original = json.loads(path.read_text())
        removed = ("error: implementer.agent_names was removed: delete it;"
                   " the optional implementer.agent_name holds the prefix of"
                   " the Implementers' names")
        for fields, name, says in (
            ({}, ALFA, None),
            ({"agent_name": "x" * 23}, "x" * 23 + "-zulu", None),
            ({"agent_name": "x" * 24}, None,
             f"agent_name has 24 characters: '{'x' * 24}'; it may have at"
             " most 23"),
            ({"agent_names": [ALFA, BRAVO]}, None, removed),
            ({"agent_names": [ALFA], "agent_name": PREFIX}, None, removed),
        ):
            with self.subTest(fields=fields):
                config = json.loads(json.dumps(original))
                del config["implementer"]["agent_name"]
                config["implementer"].update(fields)
                path.write_text(json.dumps(config))
                self.called_by(name or ALFA)
                result = self.f.cli(
                    "implementer", "name", expected=int(name is None),
                    cwd=self.f.repo)
                if says is None:
                    self.assertEqual(result["implementer"], name)
                else:
                    self.assertIn(says, result["error"])


class DiscoveryTests(Fixture, unittest.TestCase):
    def test_each_new_method_and_option_is_required(self) -> None:
        """#254 part 9."""
        for missing, says in (
            ("agent.list", "agent.list"),
            ("pane.process_info", "pane.process_info"),
            ("PaneProcessInfoParams.pane_id", "Herdr parameter definition"
             " PaneProcessInfoParams lacks: pane_id"),
            ("pane process-info --pane", "herdr pane process-info --help does"
             " not expose required syntax: --pane"),
        ):
            with self.subTest(missing=missing):
                self.f.env["FAKE_HERDR_SCHEMA_MISSING"] = missing
                rows = self.f.cli("doctor", expected=1)["diagnostics"]
                details = [
                    d["detail"] for d in rows if d["severity"] == "fail"
                    and d["check"].endswith("discovery and integration")]
                self.assertEqual(len(details), 2)
                for detail in details:
                    self.assertIn(says, detail)


if __name__ == "__main__":
    unittest.main()
