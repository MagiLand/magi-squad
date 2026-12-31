"""The final run after the approval, on both fake forges (#273).

The configured script is part of the base commit and sources a plan file
outside the repository, so each test decides what a run does. A state that
needs no run of its own is seeded as the comments that a run would post.
"""

from collections.abc import Iterator
from contextlib import chdir, contextmanager, redirect_stderr
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests._support import PROJECT_ROOT, add_src_to_path
from tests.forge_support import ForgeFixture, ForgejoFixture, is_write
from tests.integration.test_base_updates import COMPUTES_MERGES
from tests.integration.test_ci_checks import check_run, forgejo_status
from tests.integration.test_events import git_version

add_src_to_path()

from magi_squad import cli, final_run, local_ci  # noqa: E402
from magi_squad.forge import make_forge  # noqa: E402
from magi_squad.initialization import (  # noqa: E402
    GateError, MagiSquadError, load_initialized_repository,
)

SCRIPT = "scripts/Final"
OTHER = "scripts/other"
PATTERNS = {"skip_paths": ["**/*.md"],
            "skip_exceptions": ["src/**", "scripts/**"]}
EXCEPTION = "--accept-ci-exception"
QUOTE = "> Developer: go on."
FIELDS = {"script", "needed", "reason", "result", "record",
          "without_result", "another_run_allowed"}
LOG_LINE = "a line that only the log holds"


class FinalRunContract:
    """One PR whose review approves and whose one check has passed."""

    fixture: type = ForgeFixture

    def setUp(self) -> None:
        self.f = f = self.fixture()
        self.addCleanup(f.close)
        self.out = f.root / "out"
        self.out.mkdir()
        self.plan("exit 0")
        f.env.update(PLAN=str(f.root / "plan.sh"), OUT=str(self.out))
        for name, text in (
            (SCRIPT, '#!/bin/sh\n. "$PLAN"\n'),
            (OTHER, '#!/bin/sh\n. "$PLAN"\n'),
            ("scripts/no-interpreter", "#!/nonexistent/interpreter\n"),
            ("src/text.md", "one\ntwo\nthree\nfour\n"),
        ):
            path = f.repo / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
            path.chmod(0o755 if name.startswith("scripts/") else 0o644)
        f.git("add", ".")
        f.git("commit", "-m", "test: add the scripts")
        f.git("push", "origin", "main")
        f.base = f.git("rev-parse", "HEAD")
        f.initialize()
        self.configure(pr_checks=None,
                       final_run={"script": SCRIPT, **PATTERNS})
        self.head = f.candidate()
        f.create_pr()
        self.seed("passed")
        self.scratch = f.repo / ".agent-squad/review-scratch/pr1"
        self.checkout = self.scratch / "local-ci-checkout"
        self.repeats = 0

    # Forge-specific: the one check of a head, a check that a runner has not
    # taken, and a request that fails without an explanation.
    def row(self, result: str) -> dict:
        raise NotImplementedError

    def store(self, rows: list[dict]) -> object:
        raise NotImplementedError

    call = "POST /repos/MagiLand/trial/issues/1/comments"
    failure = ""

    def seed(self, *results: str) -> None:
        model = self.f.read_model()
        model.setdefault("checks", {})[self.head] = self.store(
            [self.row(result) for result in results])
        self.f.save_model(model)

    def configure(self, **values: object) -> None:
        """Set each field of the configuration, or remove it for None."""
        path = self.f.repo / ".agent-squad/config.json"
        data = {**json.loads(path.read_text()), **values}
        path.write_text(json.dumps(
            {key: value for key, value in data.items() if value is not None}))

    def plan(self, *lines: str) -> None:
        """What the script does in its next run."""
        self.f.write("plan.sh", "\n".join(lines) + "\n")

    def python(self, name: str, code: str) -> str:
        """A line of the plan that runs ``code`` on the forge's model."""
        path = self.f.write(name, (
            "import json, sys\npath = sys.argv[1]\n"
            "model = json.load(open(path))\n"
            f"{code}\njson.dump(model, open(path, 'w'))\n"))
        return shlex.join([sys.executable, path, str(self.f.model_path)])

    def approve(self, *options: str, hold: str | None = None) -> None:
        self.f.review("approved", options=options,
                      sections={"merge-hold": hold} if hold else None)

    def record(
        self, result: str, *, head: str | None = None, script: str = SCRIPT,
        who: str = "developer", second: str | None = None,
    ) -> int:
        """Seed the comment that a run posts."""
        return self.say(
            f"AGENT_SQUAD/0.5.0 FINAL_RUN head={head or self.head}"
            f" result={result}\n\n" + (
                "Final run: " + json.dumps({"script": script})
                if second is None else second), who)

    def say(self, body: str, who: str = "developer") -> int:
        model = self.f.read_model()
        model["next_id"] += 1
        ident = model["next_id"]
        when = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(
            seconds=ident)
        model["prs"]["1"].setdefault("conversation", []).append({
            "id": ident, "body": body, "user": {"login": who},
            "created_at": when.isoformat().replace("+00:00", "Z")})
        self.f.save_model(model)
        return ident

    def commit(self, *paths: str, message: str = "test: change") -> str:
        """Commit and push the worktree's ``paths``; its check passes."""
        f = self.f
        for path in paths:
            (f.worktree / path).parent.mkdir(exist_ok=True)
            with (f.worktree / path).open("a") as file:
                file.write(f"# {self.repeats}\n")
            self.repeats += 1
        f.git("add", "-A", cwd=f.worktree)
        f.git("commit", "-m", message, cwd=f.worktree)
        return self.push()

    def push(self) -> str:
        f = self.f
        f.git("push", "--force", "origin", "HEAD", cwd=f.worktree)
        self.head = f.git("rev-parse", "HEAD", cwd=f.worktree)
        self.seed("passed")
        return self.head

    def only(self, *paths: str) -> str:
        """Make a change of ``paths`` the whole pull request."""
        self.f.git("reset", "--hard", self.f.base, cwd=self.f.worktree)
        return self.commit(*paths)

    def move(self) -> None:
        """Commit a file to the base branch and push it."""
        f, name = self.f, f"base{self.repeats}.py"
        self.repeats += 1
        (f.repo / name).write_text("x = 1\n")
        f.git("add", "--", name)
        f.git("commit", "-m", "test: move the base")
        f.git("push", "origin", "main")

    def update(self) -> str:
        """Move the base, and merge it into the approved head."""
        if not COMPUTES_MERGES:
            self.skipTest("Git before 2.38 carries no approval over")
        self.move()
        self.f.git("merge", "--no-edit", "main", cwd=self.f.worktree)
        return self.push()

    def final(self, expected: int = 0) -> dict:
        return self.f.cli("pr", "final-run", "--as", "implementer", "--pr",
                          "1", expected=expected)

    def merge(self, *options: str, expected: int = 0) -> dict:
        return self.f.cli("pr", "merge", "--as", "implementer", "--pr", "1",
                          *options, expected=expected, cwd=self.f.repo)

    def permit(
        self, kind: str = "final-run", *, head: str | None = None,
        entries: list[dict] | None = None, expected: int = 0,
    ) -> dict:
        f = self.f
        if kind == "ci-exception" and entries is None:
            entries = f.status()["merge_blockers"]
        return f.cli(
            "decision", "post", "--as", "implementer", "--pr", "1",
            "--finding", "none", "--kind", kind, "--recommendation",
            "followed", "--head", head or self.head,
            *(("--ci-exception",
               f.write("entries.json", json.dumps(entries)))
              if entries is not None else ()),
            "--body", f.write("decision.md", QUOTE), expected=expected)

    def writes(self) -> int:
        return len([c for c in self.f.read_model()["calls"] if is_write(c)])

    def comments(self) -> list[str]:
        return [row["body"] for row in
                self.f.read_model()["prs"]["1"].get("conversation", [])]

    def records(self) -> list[str]:
        return [body.split("\n")[0].rpartition("result=")[2]
                for body in self.comments() if " FINAL_RUN " in body]

    def state(
        self, result: str | None, flag: str | None = None, *,
        needed: bool = True, allowed: bool = False, without: int = 0,
    ) -> dict:
        """``status`` shows this final run, and the entry that belongs to
        it; the other entries are returned with it."""
        state = self.f.status()
        run = state["final_run"]
        self.assertEqual(set(run), FIELDS)
        self.assertNotIn("final_run_permitted", state)
        self.assertEqual(
            (run["needed"], run["result"], run["another_run_allowed"],
             len(run["without_result"])),
            (needed, result, allowed, without))
        self.assertEqual(run["reason"] is not None, needed)
        self.assertEqual(run["record"] is not None, result is not None)
        for record in (run["record"], *run["without_result"]):
            if record is not None:
                self.assertEqual(set(record), {"id", "created_at", "head"})
        entries = [entry for entry in state["merge_blockers"]
                   if entry["kind"] == "final_run"]
        self.assertEqual(
            [{key: value for key, value in entry.items() if key != "message"}
             for entry in entries],
            [{"kind": "final_run", "result": result, "flag": flag}]
            if needed and result != "passed" else [])
        if entries and result == "failed":
            for part in ("head", "id"):
                self.assertIn(str(run["record"][part]), entries[0]["message"])
        elif entries:
            self.assertIn(self.head, entries[0]["message"])
            self.assertTrue(entries[0]["message"].endswith(f": {without}"))
        return state

    def refused(self, *kinds: str) -> str:
        """``pr final-run`` names exactly ``kinds`` and does nothing."""
        self.plan(': > "$OUT/ran"')
        before = self.writes()
        files = set(self.scratch.rglob("*"))
        error = self.final(expected=4)["error"]
        self.assertTrue(error.startswith(f"error: no final run: {kinds[0]}:"),
                        error)
        for kind in ("not_configured", "not_own_pr", "merge_blocked",
                     "not_needed", "already_passed", "not_allowed",
                     "script_missing", "already_running"):
            self.assertEqual(f" {kind}: " in error, kind in kinds, error)
        self.assertEqual(self.writes(), before)
        self.assertEqual(set(self.scratch.rglob("*")), files)
        self.assertFalse((self.out / "ran").exists())
        self.plan("exit 0")
        return error

    def start(self, status: int = 0) -> subprocess.Popen:
        """Start a run whose script waits for the file ``go``."""
        for name in ("started", "go"):
            (self.out / name).unlink(missing_ok=True)
        self.plan(': > "$OUT/started"',
                  'while [ -d "$OUT" ] && [ ! -e "$OUT/go" ]; do sleep 0.05;'
                  " done", f"exit {status}")
        process = subprocess.Popen(
            [sys.executable, "-m", "magi_squad", "pr", "final-run", "--as",
             "implementer", "--pr", "1", "--json"],
            cwd=self.f.worktree, env=self.f.env, text=True, shell=False,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
        )
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        self.addCleanup((self.out / "go").touch)
        end = time.monotonic() + 60
        while not (self.out / "started").exists():
            self.assertLess(time.monotonic(), end, "the script never ran")
            self.assertIsNone(process.poll(), "the run ended early")
            time.sleep(0.05)
        return process

    @contextmanager
    def in_process(self) -> Iterator[tuple]:
        """The repository and the forge, for tests that patch either."""
        with patch.dict(os.environ, self.f.env, clear=True):
            repository = load_initialized_repository(self.f.worktree)
            yield repository, make_forge(repository, "implementer")

    def direct(self, repository: object, forge: object) -> dict:
        with local_ci.plain_git(self.f.worktree) as environment:
            return final_run.pr_final_run(repository, forge, 1, environment)

    # A run and its result (criteria 1 to 3).

    def test_a_pass_lets_the_approved_head_merge(self) -> None:
        self.approve()
        self.state(None)
        before = self.writes()
        self.assertIn("no final run has passed",
                      self.merge(expected=4)["error"])
        self.assertEqual(self.writes(), before)
        self.plan(f"echo {LOG_LINE}", 'git rev-parse HEAD > "$OUT/head"',
                  'git remote > "$OUT/remotes"', 'env > "$OUT/env"')
        self.f.env["GH_TOKEN"] = "synthetic"
        result = self.final()
        self.assertEqual(self.writes(), before + 2)
        self.assertEqual((self.out / "head").read_text().strip(), self.head)
        self.assertEqual((self.out / "remotes").read_text(), "")
        self.assertNotIn("GH_TOKEN", (self.out / "env").read_text())
        self.assertFalse(self.checkout.exists())
        started, posted = self.comments()[-2:]
        second = f'Final run: {{"script": "{SCRIPT}"}}'
        for body, word in ((started, "started"), (posted, "passed")):
            self.assertEqual(body.split("\n")[:3], [
                f"AGENT_SQUAD/0.5.0 FINAL_RUN head={self.head}"
                f" result={word}", "", second])
        log = Path(result["log"]["path"])
        self.assertEqual(log.parent, self.scratch)
        self.assertRegex(log.name, rf"^final-run-{self.head}-\w+\.log$")
        self.assertIn(LOG_LINE, log.read_text())
        self.assertNotIn(LOG_LINE, "".join(self.comments()))
        self.assertNotIn(str(self.f.root), posted)
        digest = hashlib.sha256(log.read_bytes()).hexdigest()
        for line in (f"- Script: `{SCRIPT}`, exit status 0",
                     f"- Operating system: {local_ci.system_text()}",
                     f"- Started: {result['started_at']}",
                     f"- Ended: {result['ended_at']}",
                     f"- Full log: `{log.name}`, 1 lines, SHA-256"
                     f" `{digest}`"):
            self.assertIn(line, posted.split("\n"))
        self.assertEqual(set(result), {
            "head", "result", "script", "system", "started_at", "ended_at",
            "exit_status", "signal", "log", "comment", "checkout_left"})
        state = self.state("passed")
        self.assertEqual(state["merge_blockers"], [])
        self.assertEqual(state["final_run"]["record"],
                         {**result["comment"], "head": self.head})
        self.refused("already_passed")
        self.assertTrue(self.merge()["merged"])

    def test_the_plain_output_names_the_result(self) -> None:
        self.approve()
        shown = self.f.run([sys.executable, "-m", "magi_squad", "pr",
                            "final-run", "--as", "implementer", "--pr", "1"],
                           cwd=self.f.worktree)
        [log] = self.scratch.glob("final-run-*.log")
        ident = self.f.read_model()["prs"]["1"]["conversation"][-1]["id"]
        self.assertEqual((shown.returncode, shown.stdout), (
            0, f"Final run passed at {self.head}: comment {ident}, log"
            f" {log}\n"), shown.stderr)

    def test_each_run_after_a_failure_needs_a_permission(self) -> None:
        self.approve()
        for number in range(2):
            self.plan("exit 1")
            result = self.final()
            self.assertEqual((result["result"], result["exit_status"]),
                             ("failed", 1))
            self.state("failed")
            self.assertIn("the final run failed at",
                          self.merge(expected=4)["error"])
            self.refused("not_allowed")
            self.permit()
            self.assertIn(
                "Decision record: kind=final-run recommendation=followed\n\n"
                f'Final run permission: {{"head": "{self.head}"}}\n\n{QUOTE}',
                self.comments()[-1])
            self.permit(expected=4)
            self.state("failed", allowed=True)
            self.merge(expected=4)
            self.merge(EXCEPTION, expected=4)
        self.final()
        self.state("passed")
        self.assertTrue(self.merge()["merged"])

    def test_a_permission_to_merge_ends_with_the_next_result(self) -> None:
        self.approve()
        self.permit("ci-exception")
        self.state(None, EXCEPTION)
        self.assertIn("--accept-ci-exception was not given",
                      self.merge(expected=4)["error"])
        clean = self.f.read_model()
        self.record("started")
        self.record("failed")
        self.state("failed")
        self.merge(EXCEPTION, expected=4)
        self.permit("ci-exception")
        self.state("failed", EXCEPTION)
        allowed = self.f.read_model()
        self.record("failed")
        self.state("failed")
        self.merge(EXCEPTION, expected=4)
        # A pass of another script is a result too, but does not count.
        self.f.save_model(clean)
        self.record("passed", script=OTHER)
        self.state(None)
        self.f.save_model(allowed)
        self.assertTrue(self.merge(EXCEPTION)["merged"])

    def test_a_permission_without_any_result_merges(self) -> None:
        self.approve()
        self.permit("ci-exception")
        self.assertTrue(self.merge(EXCEPTION)["merged"])

    def test_only_the_latest_permission_to_merge_counts(self) -> None:
        self.approve()
        self.seed("failed")
        self.record("failed")
        entries = self.f.status()["merge_blockers"]
        self.assertEqual([entry["kind"] for entry in entries],
                         ["ci_check", "final_run"])
        # The entry must have the result that it has now.
        self.permit("ci-exception", entries=[
            {"kind": "final_run", "result": None}], expected=4)
        for wrong in ("passed", "pending"):
            self.permit("ci-exception", entries=[
                {"kind": "final_run", "result": wrong}], expected=1)
        self.permit("ci-exception", entries=entries)
        self.state("failed", EXCEPTION)
        self.permit("ci-exception", entries=entries[:1])
        self.state("failed")

    # Runs without a result (criterion 4).

    def test_a_killed_run_can_be_repeated_and_stays_listed(self) -> None:
        self.approve()
        process = self.start()
        self.state(None, without=1)
        self.refused("already_running")
        self.configure(final_run={"script": "scripts/absent"})
        self.refused("script_missing", "already_running")
        self.configure(final_run={"script": SCRIPT, **PATTERNS})
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        (self.out / "go").touch()
        state = self.state(None, without=1)
        [left] = state["final_run"]["without_result"]
        self.assertEqual(left["head"], self.head)
        self.merge(expected=4)
        self.plan("exit 0")
        self.assertEqual(self.final()["result"], "passed")
        self.assertEqual(self.records(), ["started", "started", "passed"])
        self.assertEqual(self.state("passed", without=1)["final_run"][
            "without_result"], [left])
        self.assertTrue(self.merge()["merged"])

    def test_the_two_commands_never_run_together(self) -> None:
        self.approve()
        self.configure(local_ci={"wait_minutes": 1, "script": OTHER})
        process = self.start()
        error = self.f.cli("pr", "local-ci", "--as", "implementer", "--pr",
                           "1", expected=4)["error"]
        self.assertIn("already_running: another pr local-ci or pr final-run",
                      error)
        # Both runs passed the first look at the lock.
        before = self.writes()
        with self.in_process() as (repository, forge), patch(
            "magi_squad.final_run.lock_is_held", return_value=False,
        ), self.assertRaisesRegex(GateError, "already_running"):
            self.direct(repository, forge)
        self.assertEqual(self.writes(), before)
        (self.out / "go").touch()
        output, error = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, error)
        self.assertEqual(json.loads(output)["result"], "passed")

    def test_the_state_is_read_again_under_the_lock(self) -> None:
        self.approve()
        real = local_ci.take_lock

        def late(scratch: Path) -> int | None:
            self.record("passed")
            return real(scratch)

        self.plan(': > "$OUT/ran"')
        with self.in_process() as (repository, forge), patch(
            "magi_squad.final_run.take_lock", side_effect=late,
        ), self.assertRaisesRegex(GateError, "already_passed"):
            self.direct(repository, forge)
        self.assertFalse((self.out / "ran").exists())
        self.assertEqual(self.records(), ["passed"])

    # Base updates (criterion 5).

    def test_every_record_carries_over_base_updates(self) -> None:
        self.approve()
        first = self.f.read_model()
        reviewed = self.head
        for count in (1, 2):
            self.update()
            updated = self.f.read_model()
            with self.subTest(updates=count):
                self.state(None)
                self.record("failed", head=reviewed)
                self.state("failed")
                self.refused("not_allowed")
                self.permit()
                self.state("failed", allowed=True)
                self.record("passed")
                self.state("passed")
                self.f.save_model(updated)
                self.record("passed", head=reviewed)
                self.state("passed")
                self.refused("already_passed")
                self.f.save_model(updated)
        # A record at a commit that the approval does not reach is none.
        self.record("failed", head=self.f.base)
        self.state(None)
        self.assertEqual(first["prs"]["1"].get("conversation", []), [])
        self.record("passed", head=reviewed)
        self.assertTrue(self.merge()["merged"])

    def test_permissions_carry_over_and_ci_entries_do_not(self) -> None:
        self.approve()
        self.record("failed")
        self.permit()
        self.seed("failed")
        self.permit("ci-exception")
        for _ in range(2):
            self.update()
            self.seed("failed")
            state = self.state("failed", EXCEPTION, allowed=True)
            self.assertIsNone(state["ci_exception"])
            self.assertEqual(
                [(entry["kind"], entry["flag"])
                 for entry in state["merge_blockers"]],
                [("ci_check", None), ("final_run", EXCEPTION)])
        self.merge(EXCEPTION, expected=4)
        self.seed("passed")
        self.assertTrue(self.merge(EXCEPTION)["merged"])

    def test_an_update_during_a_failing_run_hides_nothing(self) -> None:
        self.approve()
        reviewed = self.head
        process = self.start(status=1)
        self.update()
        self.state(None, without=1)
        (self.out / "go").touch()
        process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0)
        record = self.state("failed")["final_run"]["record"]
        self.assertEqual(record["head"], reviewed)
        self.refused("not_allowed")

    # Whether a run is needed (criteria 6 to 8 and 13).

    def test_exempt_files_need_no_run(self) -> None:
        self.only("a.md", "deep/b.md")
        self.approve()
        self.state(None, needed=False)
        self.refused("not_needed")
        self.permit(expected=4)
        self.assertTrue(self.merge()["merged"])

    def test_every_other_file_needs_one(self) -> None:
        f = self.f

        def renamed() -> None:
            f.git("reset", "--hard", f.base, cwd=f.worktree)
            f.git("mv", "src/text.md", "text.md", cwd=f.worktree)
            self.commit()

        for change, patterns, reason in (
            (lambda: self.only("a.md", "src/a.md"), PATTERNS, "src/a.md"),
            (renamed, PATTERNS, "src/text.md"),
            (lambda: self.only("a.md"), {}, "a.md"),
            (lambda: self.only("a.md"), {"skip_paths": []}, "a.md"),
        ):
            with self.subTest(reason=reason, patterns=patterns):
                self.configure(final_run={"script": SCRIPT, **patterns})
                change()
                self.approve()
                self.assertIn(
                    reason, self.state(None)["final_run"]["reason"])
        self.configure(max_review_passes=9, final_run={
            "script": SCRIPT, "skip_paths": ["*.md"], "skip_exceptions": []})
        self.state(None, needed=False)

    def test_only_exempt_files_since_a_pass_need_no_run(self) -> None:
        self.approve()
        self.record("passed")
        passed = self.head
        self.commit("a.md")
        # Not approved yet: nothing is known.
        run = self.f.status()["final_run"]
        self.assertEqual(run, {
            "script": SCRIPT, "needed": None, "reason": None, "result": None,
            "record": None, "without_result": [],
            "another_run_allowed": False})
        self.approve()
        self.state(None, needed=False)
        self.commit("src/b.md")
        self.approve()
        reason = self.state(None)["final_run"]["reason"]
        self.assertIn("src/b.md", reason)
        self.assertIn(passed, reason)

    def test_a_changed_script_always_needs_a_run(self) -> None:
        self.configure(final_run={"script": SCRIPT, "skip_paths": ["**"]})
        self.approve()
        self.state(None, needed=False)
        self.commit(SCRIPT)
        self.approve()
        self.assertIn("script", self.state(None)["final_run"]["reason"])
        self.final()
        self.state("passed")
        self.commit("a.md")
        self.approve()
        self.assertIn("script", self.state(None)["final_run"]["reason"])

    def test_a_name_that_differs_in_case_only_is_the_script(self) -> None:
        f = self.f
        self.configure(final_run={"script": SCRIPT, "skip_paths": ["**"]})
        blob = f.git("rev-parse", f"HEAD:{SCRIPT}", cwd=f.worktree)
        f.git("update-index", "--add", "--cacheinfo",
              f"100755,{blob},scripts/final", cwd=f.worktree)
        f.git("commit", "-m", "test: add an alias", cwd=f.worktree)
        self.push()
        self.approve()
        self.assertIn("script", self.state(None)["final_run"]["reason"])

    def test_a_pass_counts_for_its_script_and_a_failure_always(self) -> None:
        self.approve()
        clean = self.f.read_model()
        self.record("passed")
        self.state("passed")
        self.configure(final_run={"script": OTHER, **PATTERNS})
        self.state(None)
        self.assertEqual(self.final()["script"], OTHER)
        self.state("passed")
        self.f.save_model(clean)
        self.record("failed")
        self.state("failed")
        self.refused("not_allowed")

    def test_a_missing_or_replaced_commit_is_no_way_past_it(self) -> None:
        f = self.f
        self.approve()
        clean = f.read_model()
        self.record("passed", head="1" * 40)
        self.state(None)
        f.save_model(clean)
        # A commit that changes nothing, in place of the reviewed one.
        same = f.git("commit-tree", f"{f.base}^{{tree}}", "-p", f.base,
                     "-m", "test: nothing", cwd=f.worktree)
        f.git("replace", self.head, same)
        self.assertEqual(f.git("diff", "--name-only", f.base, self.head), "")
        self.state(None)
        self.merge(expected=4)
        f.git("replace", "-d", self.head)
        # A pass outside the history, which a graft puts into it.
        tree = f.git("rev-parse", f"{self.head}^{{tree}}")
        beside = f.git("commit-tree", tree, "-p", f.base, "-m",
                       "test: beside", cwd=f.worktree)
        self.record("passed", head=beside)
        (f.repo / ".git/info").mkdir(exist_ok=True)
        (f.repo / ".git/info/grafts").write_text(f"{self.head} {beside}\n")
        f.git("merge-base", "--is-ancestor", beside, self.head)
        self.state(None)
        self.merge(expected=4)

    def test_a_pass_that_git_cannot_compare_hides_no_change(self) -> None:
        f = self.f
        self.approve()
        self.record("passed")
        self.commit("src/code.py")
        self.record("passed")
        second = self.head
        f.git("rm", "-q", "src/code.py", cwd=f.worktree)
        self.commit("a.md")
        self.approve()
        # Only the first of the two passes is one that exempt files follow.
        self.assertIn(second, self.state(None)["final_run"]["reason"])
        tools = f.root / "failing-git"
        tools.mkdir()
        (tools / "git").write_text(
            f'#!/bin/sh\n[ "$*" != "merge-base --is-ancestor {second}'
            f' {self.head}" ] || exit 128\n'
            f'exec {shlex.quote(shutil.which("git"))} "$@"\n')
        (tools / "git").chmod(0o755)
        f.env["PATH"] = f'{tools}:{f.env["PATH"]}'
        reason = self.state(None)["final_run"]["reason"]
        self.assertIn(f"git cannot tell whether {second}", reason)
        self.merge(expected=4)

    def test_a_commit_with_a_pass_is_read_only_here(self) -> None:
        from magi_squad.commands import is_local_ancestor

        f = self.f
        origin, partial = f.root / "whole", f.root / "partial"
        f.git("clone", "-q", str(f.repo), str(origin), cwd=f.root)
        for name in ("allowFilter", "allowAnySHA1InWant"):
            f.git("config", f"uploadpack.{name}", "true", cwd=origin)
        f.git("clone", "-q", "--filter=blob:none", origin.as_uri(),
              str(partial), cwd=f.root)
        head = f.git("rev-parse", "HEAD", cwd=partial)
        parent = f.git("rev-parse", "HEAD~", cwd=partial)
        tree = f.git("rev-parse", "HEAD^{tree}", cwd=origin)
        beside = f.git("commit-tree", tree, "-m", "test: beside", cwd=origin)
        self.assertTrue(is_local_ancestor(partial, parent, head))
        self.assertFalse(is_local_ancestor(partial, head, parent))
        # An earlier Git tries to fetch it and is refused, which is an error.
        if git_version() >= (2, 45):
            self.assertFalse(is_local_ancestor(partial, beside, head))
            self.assertEqual(subprocess.run(
                ["git", "cat-file", "--batch-check"], cwd=partial,
                shell=False, check=True, input=beside, capture_output=True,
                text=True, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            ).stdout, f"{beside} missing\n")
        with self.assertRaisesRegex(MagiSquadError, "cannot read the commit"):
            is_local_ancestor(origin, tree, head)
        damaged = origin / ".git/objects" / beside[:2] / beside[2:]
        damaged.chmod(0o644)
        damaged.write_text("damaged\n")
        with self.assertRaisesRegex(MagiSquadError, "cannot read the commit"):
            is_local_ancestor(origin, beside, head)

    def test_what_git_cannot_answer_leaves_the_run_needed(self) -> None:
        self.only("a.md")
        self.approve()
        with self.in_process() as (repository, _), patch(
            "magi_squad.commands.path_diff",
            side_effect=MagiSquadError("git diff\nfailed"),
        ):
            from magi_squad.commands import final_run_reason

            self.assertEqual(
                final_run_reason(
                    repository.root, repository.configuration.final_run,
                    self.f.base, self.head, []),
                "the changed files could not be compared: git diff failed")

    # The refusals (criterion 9).

    def test_a_run_waits_for_everything_before_it(self) -> None:
        self.assertIn("not approved", self.refused("merge_blocked"))
        self.approve()
        for results, part in (
            ((), "no check was found"), (("pending",), "is pending"),
            (("failed",), "is failed"),
        ):
            with self.subTest(results=results):
                self.seed(*results)
                self.assertIn(part, self.refused("merge_blocked"))
        self.permit("ci-exception", entries=[
            entry for entry in self.f.status()["merge_blockers"]
            if entry["kind"] == "ci_check"])
        self.assertEqual(self.final()["result"], "passed")
        self.assertTrue(self.merge(EXCEPTION)["merged"])

    def test_a_hold_and_a_moved_base_do_not_stop_a_run(self) -> None:
        self.approve(hold="Item 3: rules.")
        self.move()
        self.assertEqual(
            [entry["kind"] for entry in self.f.status()["merge_blockers"]],
            ["merge_hold", "base_moved", "final_run"])
        self.assertEqual(self.final()["result"], "passed")

    def test_an_accepted_local_pass_counts_as_passed_checks(self) -> None:
        self.configure(local_ci={"wait_minutes": 1, "script": OTHER})
        self.approve("--local-ci", "accepted, it covers the change")
        self.seed("pending")
        self.record("passed")
        # A final run is no local pass, and a local pass no final run.
        self.assertEqual(
            [(entry["kind"], entry["flag"])
             for entry in self.f.status()["merge_blockers"]],
            [("ci_check", None)])
        model = self.f.read_model()
        del model["prs"]["1"]["conversation"][-1]
        self.f.save_model(model)
        self.refused("merge_blocked")
        self.say(f"AGENT_SQUAD/0.5.0 LOCAL_CI head={self.head}"
                 " result=passed\n\nPassed.")
        self.state(None)
        self.assertEqual(self.final()["result"], "passed")
        self.assertEqual(
            [(entry["kind"], entry["flag"])
             for entry in self.f.status()["merge_blockers"]],
            [("ci_check", "--accept-local-ci")])

    def test_the_other_refusals(self) -> None:
        f = self.f
        self.configure(final_run={"script": "scripts/absent"})
        self.assertIn("scripts/absent",
                      self.refused("merge_blocked", "script_missing"))
        self.approve()
        self.refused("script_missing")
        self.record("failed")
        self.refused("not_allowed", "script_missing")
        self.configure(final_run={"script": "src/text.md"})
        self.assertIn("executable",
                      self.refused("not_allowed", "script_missing"))
        self.configure(final_run={"script": SCRIPT})
        f.git("commit", "--allow-empty", "-m", "test: unpushed",
              cwd=f.worktree)
        self.refused("not_own_pr", "merge_blocked")
        self.configure(final_run=None)
        self.refused("not_configured")

    # Whose records count (criterion 10).

    def test_only_a_valid_record_of_the_implementer_counts(self) -> None:
        self.approve()
        kinds = []
        for who, second, kind in (
            ("reviewer", None, "unauthorized"),
            ("stranger", None, "unauthorized"),
            ("developer", "no line", "malformed"),
            ("developer", 'Final run: {"script": 1}', "malformed"),
            ("developer", 'Final run: {"script": "a", "b": 1}', "malformed"),
            ("developer", "Final run: [", "malformed"),
        ):
            for result in ("failed", "passed"):
                self.record(result, who=who, second=second)
                kinds.append(kind)
        state = self.state(None)
        self.assertEqual([d["kind"] for d in state["diagnostics"]], kinds)

    def test_a_record_in_another_form_has_no_effect(self) -> None:
        self.approve()
        self.permit("ci-exception")
        self.state(None, "--accept-ci-exception")
        line = "Final run: " + json.dumps({"script": SCRIPT})
        tails = ["\n" + line, "\n\n\n" + line, "\n\n " + line,
                 "\n \n" + line, "\n\n\r\n" + line,
                 '\n\nFinal run: {"script": "scripts/é"}']
        tails += ["\n\nFinal run: " + json.dumps({"script": script})
                  for script in ("", "/a", "./a", "../a", "a/../b", "a\0b")]
        for tail in tails:
            for result in ("started", "failed", "passed"):
                self.say(f"AGENT_SQUAD/0.5.0 FINAL_RUN head={self.head}"
                         f" result={result}{tail}")
        state = self.state(None, "--accept-ci-exception")
        self.assertEqual([d["kind"] for d in state["diagnostics"]],
                         ["malformed"] * 3 * len(tails))
        # A character outside ASCII is valid as an escape.
        self.record("failed", script="scripts/é")
        self.state("failed")

    def test_a_short_commit_id_names_no_commit(self) -> None:
        class Fixture(self.fixture):
            def git(self, *arguments: str, **options: object) -> str:
                self.env["GIT_DEFAULT_HASH"] = "sha256"
                return super().git(*arguments, **options)

        self.fixture = Fixture
        self.setUp()
        self.assertEqual(len(self.head), 64)
        self.approve()
        for result in ("started", "failed", "passed"):
            self.record(result, head=self.head[:40])
        state = self.state(None)
        self.assertEqual([d["kind"] for d in state["diagnostics"]],
                         ["malformed"] * 3)
        self.merge(expected=4)
        self.record("passed")
        self.assertTrue(self.merge()["merged"])

    # The permission for another run (criterion 11).

    def test_the_permission_is_refused_when_nothing_asks_for_it(self) -> None:
        f = self.f
        self.assertIn("not approved", self.permit(expected=4)["error"])
        self.approve()
        before = self.writes()
        self.assertIn("no final run has failed",
                      self.permit(expected=4)["error"])
        self.assertIn("--head", self.permit(
            head=f.base, expected=4)["error"])
        self.assertIn("requires --head", f.decision(
            kind="final-run", expected=1)["error"])
        f.decision(kind="final-run", budget=9, expected=1)
        self.permit(entries=[], expected=1)
        self.assertEqual(self.writes(), before)
        # A start without a result has the Developer's words to record.
        self.record("started")
        self.permit()
        self.state(None, without=1)
        self.permit(expected=4)
        self.record("started")
        self.permit()
        self.record("failed")
        self.permit()
        self.state("failed", allowed=True, without=1)
        self.permit(expected=4)
        self.record("started")
        self.permit()
        self.state("failed", allowed=True, without=2)
        self.record("passed")
        self.assertIn("has passed", self.permit(expected=4)["error"])
        self.configure(final_run=None)
        self.assertIn("no final_run", self.permit(expected=4)["error"])

    def test_a_pass_of_another_script_ends_the_permission(self) -> None:
        self.approve()
        self.record("failed")
        self.permit()
        self.record("passed")
        self.configure(final_run={"script": OTHER, **PATTERNS})
        self.state("failed")
        self.refused("not_allowed")
        self.permit()
        self.assertEqual(self.final()["result"], "passed")

    def test_the_permission_is_a_record_and_lifts_nothing(self) -> None:
        f = self.f
        f.review("needs_human")
        permission = (
            "AGENT_SQUAD/0.5.0 DECISION finding=none\n\nDecision record:"
            " kind=final-run recommendation=followed\n\nFinal run"
            f' permission: {{"head": "{self.head}"}}\n\n{QUOTE}')
        self.say(permission)
        state = f.status()
        self.assertTrue(state["gates"]["needs_decision"])
        self.assertEqual(state["decisions"][-1]["kind"], "final-run")
        self.assertEqual(state["general_decisions"], [])
        f.cli("stop", "post", "--as", "implementer", "--pr", "1", "--head",
              self.head, "--reason", "budget", "--body",
              f.write("stop.md", "Stopped."))
        self.say(permission)
        self.assertTrue(f.status()["gates"]["stopped"])
        f.decision(kind="closing-pass", budget=5)
        self.say(permission)
        state = f.status()
        self.assertIsNotNone(state["closing_pass"])
        self.assertEqual(
            [d["kind"] for d in state["general_decisions"]],
            ["closing-pass"])
        for line in ("", "Final run permission: {}",
                     'Final run permission: {"head": "abc"}'):
            with self.subTest(line=line):
                self.say(permission.replace(
                    f'Final run permission: {{"head": "{self.head}"}}', line))
                state = f.status()
                self.assertEqual(state["decisions"][-1]["kind"], "unknown")
                self.assertEqual(state["diagnostics"][-1]["kind"],
                                 "malformed_decision_record")

    # Failures around a run (criterion 12).

    def test_nothing_is_posted_without_a_copy(self) -> None:
        self.approve()
        before = self.writes()
        self.checkout.mkdir(parents=True)
        (self.checkout / "mine").write_text("mine\n")
        self.assertIn("cannot make a new checkout",
                      self.final(expected=1)["error"])
        (self.checkout / "mine").unlink()
        with self.in_process() as (repository, forge), patch(
            "magi_squad.local_ci.clone",
            side_effect=MagiSquadError("cannot make a checkout"),
        ), self.assertRaisesRegex(MagiSquadError, "nothing was posted"):
            self.direct(repository, forge)
        self.assertEqual(self.writes(), before)

    def no_run_in_another_checkout(self, error: str, before: int) -> None:
        self.assertIn(f"does not hold {SCRIPT} as the commit has it", error)
        self.assertIn("nothing was posted", error)
        self.assertEqual(self.writes(), before)
        self.assertFalse((self.out / "ran").exists())
        self.assertFalse(self.checkout.exists())

    def test_another_file_in_the_place_of_the_script_is_no_run(self) -> None:
        self.approve()
        self.plan(': > "$OUT/ran"')
        real, before = local_ci.clone, self.writes()

        def other_text(path: Path) -> None:
            path.write_text("#!/bin/sh\nexit 0\n")

        def no_program(path: Path) -> None:
            path.chmod(0o644)

        def link(path: Path) -> None:
            path.rename(path.with_name("moved"))
            path.symlink_to("moved")

        def linked_folder(path: Path) -> None:
            path.parent.rename(path.parent.with_name("moved"))
            path.parent.symlink_to("moved")

        for change in (other_text, no_program, link, linked_folder):
            def clone(checkout: object, head: str) -> None:
                real(checkout, head)
                change(checkout.path / SCRIPT)

            with self.subTest(change=change.__name__), self.in_process(
            ) as (repository, forge), patch(
                "magi_squad.local_ci.clone", clone,
            ), self.assertRaises(MagiSquadError) as caught:
                self.direct(repository, forge)
            self.no_run_in_another_checkout(str(caught.exception), before)

    def test_a_name_that_collides_with_the_script_is_no_run(self) -> None:
        f = self.f
        (f.root / "Case").touch()
        if not (f.root / "case").exists():
            self.skipTest("this file system tells letter case apart")
        f.git("config", "core.ignorecase", "false")
        blob = f.git("hash-object", "-w", f.write("other", "#!/bin/sh\n"),
                     cwd=f.worktree)
        f.git("update-index", "--add", "--cacheinfo",
              f"100755,{blob},{SCRIPT.lower()}", cwd=f.worktree)
        f.git("commit", "-m", "test: add an alias", cwd=f.worktree)
        self.push()
        self.approve()
        self.plan(': > "$OUT/ran"', "exit 7")
        before = self.writes()
        self.no_run_in_another_checkout(
            self.final(expected=1)["error"], before)
        self.merge(expected=4)

    def test_a_script_that_git_converts_still_runs(self) -> None:
        f = self.f
        (f.worktree / ".gitattributes").write_text("scripts/* ident\n")
        with (f.worktree / SCRIPT).open("a") as file:
            file.write("# $Id$\n")
        self.commit()
        self.approve()
        self.plan("! grep -q 'Id[$]' \"$0\"")
        self.assertEqual(self.final()["result"], "passed")

    def test_a_scratch_folder_that_is_a_link_is_refused(self) -> None:
        self.approve()
        elsewhere = self.f.root / "elsewhere"
        elsewhere.mkdir()
        self.scratch.parent.mkdir(exist_ok=True)
        self.scratch.symlink_to(elsewhere)
        before = self.writes()
        self.assertIn("symlink", self.final(expected=1)["error"])
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertEqual(self.writes(), before)

    def test_an_unconfirmed_start_runs_no_script(self) -> None:
        self.approve()
        self.plan(': > "$OUT/ran"')
        self.f.settings(call_failures={self.call: self.failure})
        error = self.final(expected=1)["error"]
        self.assertIn("did not confirm the comment with the start", error)
        self.assertIn("the script did not run", error)
        self.f.settings(call_failures={})
        with self.in_process() as (repository, forge):
            self.answer_with_another_comment(forge, 1)
            with self.assertRaisesRegex(MagiSquadError, "with the start"):
                self.direct(repository, forge)
        self.assertFalse((self.out / "ran").exists())
        self.assertFalse(self.checkout.exists())
        self.assertEqual(list(self.scratch.glob("*.log")), [])

    def test_an_answer_that_cannot_be_read_confirms_nothing(self) -> None:
        self.approve()
        self.plan("exit 1")
        for number, text in ((1, "the script did not run"),
                             (2, "the script failed, and its log is")):
            with self.subTest(number=number), self.in_process() as (
                    repository, forge):
                calls = iter(range(1, 3))
                real = forge.comment

                def comment(pr: int, body: str) -> object:
                    if next(calls) == number:
                        raise RecursionError
                    return real(pr, body)

                forge.comment = comment
                with self.assertRaisesRegex(MagiSquadError, text):
                    self.direct(repository, forge)

    def answer_with_another_comment(self, forge: object, number: int) -> None:
        """Let the forge answer the comment of this number with another."""
        real, seen = forge.comment, []

        def comment(pr: int, body: str) -> object:
            seen.append(body)
            return real(pr, body + (" more" if len(seen) == number else ""))

        forge.comment = comment

    def test_a_script_that_cannot_start_leaves_a_start(self) -> None:
        self.configure(final_run={"script": "scripts/no-interpreter"})
        self.approve()
        error = self.final(expected=1)["error"]
        self.assertIn("could not be started", error)
        self.assertIn("no result was posted", error)
        self.state(None, without=1)
        self.assertEqual(self.records(), ["started"])
        self.assertFalse(self.checkout.exists())

    def test_an_unconfirmed_result_is_named_in_the_error(self) -> None:
        self.approve()
        fail = self.python("fail.py", (
            "model['settings']['call_failures'] ="
            f" {{{self.call!r}: {self.failure!r}}}"))
        for status, word in ((1, "failed"), (0, "passed")):
            with self.subTest(word=word):
                self.f.settings(call_failures={})
                before = len(self.records())
                self.plan(fail, f"exit {status}")
                error = self.final(expected=1)["error"]
                self.assertIn("did not confirm the comment with the result",
                              error)
                self.assertIn(f"the script {word}, and its log is "
                              f"{self.scratch}/final-run-{self.head}-", error)
                self.assertEqual(self.records()[before:], ["started"])
        self.f.settings(call_failures={})
        self.state(None, without=2)
        self.plan("exit 1")
        with self.in_process() as (repository, forge):
            self.answer_with_another_comment(forge, 2)
            with self.assertRaisesRegex(MagiSquadError, "the script failed"):
                self.direct(repository, forge)

    def test_a_log_that_is_lost_still_names_the_result(self) -> None:
        self.approve()
        for name in ("local_ci.keep_output", "final_run.read_log"):
            for status, word in ((1, "failed"), (0, "passed")):
                with self.subTest(name=name, word=word):
                    self.plan(f"exit {status}")
                    error = io.StringIO()
                    with self.in_process(), patch(
                        f"magi_squad.{name}", side_effect=OSError("full"),
                    ), chdir(self.f.worktree), redirect_stderr(error):
                        status = cli.main(["pr", "final-run", "--as",
                                           "implementer", "--pr", "1"])
                    self.assertEqual(status, 1)
                    self.assertRegex(error.getvalue(),
                                     f"^error: .*the script {word}.*full")
        self.assertEqual(set(self.records()), {"started"})

    @unittest.skipIf(os.geteuid() == 0, "root removes the locked directory")
    def test_a_copy_that_stays_gives_exit_three(self) -> None:
        self.approve()
        self.plan("mkdir locked && : > locked/file && chmod 500 locked")
        self.addCleanup(lambda: [
            path.chmod(0o700) for path in self.scratch.glob("*/locked")])
        result = self.f.run(
            [sys.executable, "-m", "magi_squad", "pr", "final-run", "--as",
             "implementer", "--pr", "1", "--json"], cwd=self.f.worktree)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("could not be removed",
                      json.loads(result.stdout)["checkout_left"])
        self.state("passed")

    def test_the_result_is_posted_for_what_was_tested(self) -> None:
        self.approve()
        tested, worktree = self.head, shlex.quote(str(self.f.worktree))
        self.plan(
            f"git -C {worktree} commit -q --allow-empty -m 'test: x'",
            f"git -C {worktree} push -q origin HEAD",
            self.python("close.py", "model['prs']['1']['state'] = 'closed'"),
            "exit 1")
        self.assertEqual(self.final()["head"], tested)
        self.assertEqual(self.records(), ["started", "failed"])
        self.assertIn(f"head={tested} result=failed", self.comments()[-1])

    # Without the configuration, and the event store (criterion 14, part E).

    def test_without_the_configuration_nothing_changes(self) -> None:
        self.configure(final_run=None)
        self.approve()
        self.record("failed")
        state = self.f.status()
        self.assertIsNone(state["final_run"])
        self.assertEqual(state["merge_blockers"], [])
        self.assertTrue(self.merge()["merged"])

    def test_the_event_has_no_outcome(self) -> None:
        self.approve()
        self.final()
        [store] = Path(self.f.env["XDG_STATE_HOME"]).rglob("*.jsonl")
        event = json.loads(store.read_text().splitlines()[-1])
        self.assertEqual(
            (event["group"], event["command"], event["outcome"]),
            ("pr", "final-run", None))


class GitHubFinalRunTests(FinalRunContract, unittest.TestCase):
    failure = "gh: HTTP 502"

    def row(self, result: str) -> dict:
        if result == "pending":
            return check_run("unit", None, status="queued")
        return check_run("unit", {"passed": "success"}.get(result, "failure"))

    def store(self, rows: list[dict]) -> object:
        return {"check_runs": rows}


class ForgejoFinalRunTests(FinalRunContract, unittest.TestCase):
    fixture = ForgejoFixture
    failure = "drop"

    def row(self, result: str) -> dict:
        return {
            **forgejo_status("unit", {
                "passed": "success", "failed": "failure"}.get(result, result)),
            "description": "Waiting to run" if result == "pending" else ""}

    def store(self, rows: list[dict]) -> object:
        return rows


class ScriptTests(unittest.TestCase):
    """``scripts/final-run`` of this repository, with stand-ins for the two
    programs that it runs."""

    def run_script(self, system: str, failing: str = "") -> tuple:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, text in (
                ("uname", f"echo {system}"),
                ("make", f'echo "$PWD: $*" >> {shlex.quote(folder)}/calls\n'
                         f'[ "$1" != "{failing}" ] || exit 7'),
            ):
                (root / name).write_text(f"#!/bin/sh\n{text}\n")
                (root / name).chmod(0o755)
            result = subprocess.run(
                [str(PROJECT_ROOT / "scripts/final-run")], cwd=root,
                env={**os.environ, "PATH": f"{root}:{os.environ['PATH']}"},
                shell=False, check=False, capture_output=True, text=True)
            calls = root / "calls"
            return result, (calls.read_text().splitlines()
                            if calls.exists() else [])

    def test_it_makes_the_environment_and_runs_the_suite(self) -> None:
        both = [f"{PROJECT_ROOT}: venv", f"{PROJECT_ROOT}: test JOBS=6"]
        for failing, status, calls in (
            ("", 0, both), ("venv", 7, both[:1]), ("test", 7, both),
        ):
            with self.subTest(failing=failing):
                result, made = self.run_script("Darwin", failing)
                self.assertEqual((result.returncode, made), (status, calls),
                                 result.stderr)

    def copy(self, root: Path, recipe: str) -> Path:
        """A repository with this script and a small Makefile."""
        script = root / "repo/scripts/final-run"
        script.parent.mkdir(parents=True)
        shutil.copy(PROJECT_ROOT / "scripts/final-run", script)
        (root / "repo/Makefile").write_text(
            f"venv:\n\t@:\ntest:\n\t{recipe}\n")
        (root / "uname").write_text("#!/bin/sh\necho Darwin\n")
        (root / "uname").chmod(0o755)
        return script

    def test_no_inherited_option_of_make_hides_a_failure(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = self.copy(root, "exit 7")
            (root / "ignore.mk").write_text(".IGNORE:\n")
            for name, value in (
                ("MAKEFLAGS", "n"), ("MAKEFLAGS", "i"), ("MAKEFLAGS", "t"),
                ("MAKEFLAGS", "q"), ("MFLAGS", "-n"), ("GNUMAKEFLAGS", "-n"),
                ("GNUMAKEFLAGS", "-i"), ("MAKEFILES", f"{root}/ignore.mk"),
            ):
                with self.subTest(name=name, value=value):
                    result = subprocess.run(
                        [str(script)], cwd=root, shell=False, check=False,
                        capture_output=True, text=True, env={
                            **os.environ, name: value,
                            "PATH": f"{root}:{os.environ['PATH']}"})
                    self.assertEqual(result.returncode, 2, result.stdout)
                    self.assertIn("exit 7", result.stdout)

    def test_no_inherited_python_setting_replaces_the_runner(self) -> None:
        # A byte that is no text, in the setting or in another variable.
        byte = os.fsdecode(b"\xff")
        for name, value, other in (
            ("PYTHON", "python3 -V", ""), ("PYTHON", "true", ""),
            ("PYTHON", "python3 -V", byte), ("PYTHON", f"true {byte}", ""),
            ("PYTHONOPTIMIZE", "1", ""), ("PYTHONOPTIMIZE", "1", byte),
        ):
            with self.subTest(name=name, value=value, other=other), \
                    tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                script = self.copy(root, "")
                shutil.copy(PROJECT_ROOT / "Makefile", root / "repo/Makefile")
                (script.parent / "run-test-files").write_text(
                    "import sys\nopen('ran', 'w').write(' '.join("
                    "sys.argv[1:]))\nassert False, 'a failing test'\n")
                (root / "uv").write_text(
                    '#!/bin/sh\n[ "$1" = venv ] || exit 0\n'
                    'mkdir -p .venv/bin\nln -s "$RUNNER" .venv/bin/python\n')
                (root / "uv").chmod(0o755)
                result = subprocess.run(
                    [str(script)], cwd=root, shell=False, check=False,
                    capture_output=True, text=True, env={
                        **os.environ, name: value, "A_TEXT": other,
                        "LC_ALL": "en_US.UTF-8", "RUNNER": sys.executable,
                        "PATH": f"{root}:{os.environ['PATH']}"})
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn("a failing test", result.stderr)
                self.assertEqual((root / "repo/ran").read_text(), "--jobs 6")

    def test_it_stops_when_the_settings_cannot_be_listed(self) -> None:
        for name, status in (("env", 1), ("sed", 1), (None, 0)):
            with self.subTest(name=name), \
                    tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                script = self.copy(root, ": > ran")
                if name is not None:
                    (root / name).write_text("#!/bin/sh\nexit 1\n")
                    (root / name).chmod(0o755)
                result = subprocess.run(
                    [str(script)], cwd=root, shell=False, check=False,
                    capture_output=True, env={
                        **os.environ, "PATH": f"{root}:{os.environ['PATH']}"})
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual((root / "repo/ran").exists(), name is None)

    def test_a_relative_call_stays_in_its_repository(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            self.copy(root, "pwd -P > ran")
            (root / "other/repo/scripts").mkdir(parents=True)
            shutil.copy(root / "repo/Makefile", root / "other/repo/Makefile")
            subprocess.run(
                ["repo/scripts/final-run"], cwd=root, shell=False, check=True,
                capture_output=True, env={
                    **os.environ, "CDPATH": str(root / "other"),
                    "PATH": f"{root}:{os.environ['PATH']}"})
            self.assertEqual((root / "repo/ran").read_text(),
                             f"{root}/repo\n")
            self.assertFalse((root / "other/repo/ran").exists())

    def test_it_stops_on_another_system(self) -> None:
        result, made = self.run_script("Linux")
        self.assertEqual((result.returncode, made), (1, []))
        self.assertIn("macOS only", result.stderr)

    def test_git_holds_it_as_an_executable_file(self) -> None:
        if not (PROJECT_ROOT / ".git").exists():
            self.skipTest("a source export has no Git index")
        entry = subprocess.run(
            ["git", "ls-files", "-s", "scripts/final-run"], cwd=PROJECT_ROOT,
            shell=False, check=True, capture_output=True, text=True).stdout
        self.assertEqual(entry[:6], "100755")


if __name__ == "__main__":
    unittest.main()
