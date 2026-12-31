"""An approval carries over to a base update, on both fake forges (#250)."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import unittest
from unittest.mock import patch

from tests._support import add_src_to_path
from tests.forge_support import ForgeFixture, ForgejoFixture, finding
from tests.integration.test_ci_checks import check_run, forgejo_status

add_src_to_path()

from magi_squad.forge import make_forge  # noqa: E402
from magi_squad.initialization import (  # noqa: E402
    load_initialized_repository,
)

MOVED = {"kind": "base_moved", "flag": None}
LINES = "".join(f"line{n} = {n}\n" for n in range(9))
CONCLUSIONS = {
    "passed": "success", "failed": "failure", "skipped": "skipped",
}


# Git 2.38 and later. An older one recognizes no base update, so only the
# test of that case can run with it.
USAGE = subprocess.run(
    ["git", "merge-tree", "-h"], capture_output=True, text=True)
COMPUTES_MERGES = "--write-tree" in USAGE.stdout + USAGE.stderr


class BaseUpdateContract:
    """One open PR whose repository runs checks."""

    fixture: type = ForgeFixture
    # GitHub replaces the state of a dismissed review.
    dismissed = "forge review state is not APPROVED"

    def setUp(self) -> None:
        if not COMPUTES_MERGES and self._testMethodName != (
                "test_a_git_that_cannot_compute_the_merge"):
            self.skipTest("this Git has no merge-tree --write-tree")
        self.f = f = self.fixture()
        self.addCleanup(f.close)
        f.initialize()
        self.configure(pr_checks=None)

    def open(self, **files: str) -> None:
        """Commit ``files`` to the base, then open the PR."""
        f = self.f
        if files:
            for name, text in files.items():
                (f.repo / name).write_text(text)
            f.git("add", "--", *files)
            f.git("commit", "-m", "test: add files")
            f.git("push", "origin", "main")
            f.base = f.git("rev-parse", "HEAD")
        self.reviewed = f.candidate()
        f.create_pr()

    def approve(self, *options: str, hold: str | None = None) -> None:
        self.f.review(
            "approved", options=options,
            sections={"merge-hold": hold} if hold else None)
        self.f.decision(merge_instruction="record", body="")

    def configure(self, **values: object) -> None:
        """Set each field of the configuration, or remove it for None."""
        path = self.f.repo / ".agent-squad/config.json"
        data = {**json.loads(path.read_text()), **values}
        path.write_text(json.dumps(
            {key: value for key, value in data.items() if value is not None}))

    def move(self, name: str, text: str = "x = 1\n") -> str:
        """Commit one file to the checked-out base branch and push it."""
        f = self.f
        (f.repo / name).write_text(text)
        f.git("add", "--", name)
        f.git("commit", "-m", "test: move the base")
        f.git("push", "--force", "origin", "HEAD")
        return f.git("rev-parse", "HEAD")

    def publish(self) -> str:
        self.f.git("push", "--force", "origin", "HEAD", cwd=self.f.worktree)
        return self.f.git("rev-parse", "HEAD", cwd=self.f.worktree)

    def update(self, base: str = "main") -> str:
        self.f.git("merge", "--no-edit", base, cwd=self.f.worktree)
        return self.publish()

    def commit(self, name: str, text: str) -> None:
        """Finish a merge, or make an ordinary commit, in the worktree."""
        f = self.f
        (f.worktree / name).write_text(text)
        f.git("add", "--", name, cwd=f.worktree)
        f.git("commit", "-m", "test: commit by hand", cwd=f.worktree)

    # Forge-specific: a head's checks, and a dismissed review.
    def store(self, checks: tuple[tuple[str, str], ...]) -> object:
        raise NotImplementedError

    def dismiss(self, review: dict) -> None:
        raise NotImplementedError

    def seed(self, head: str, *checks: tuple[str, str]) -> None:
        model = self.f.read_model()
        model.setdefault("checks", {})[head] = self.store(checks)
        self.f.save_model(model)

    def approval(self) -> dict:
        return self.f.status()["approval"]

    def entries(self) -> list[dict]:
        return [{key: value for key, value in entry.items()
                 if key != "message"}
                for entry in self.f.status()["merge_blockers"]]

    def merge(self, *options: str, expected: int = 0) -> dict:
        return self.f.cli("pr", "merge", "--as", "implementer", "--pr", "1",
                          *options, expected=expected, cwd=self.f.repo)

    def carried(self, *updates: tuple[str, str]) -> dict:
        """The approval holds through ``updates``, each a head and the base
        commit that it merged."""
        state = self.f.status()
        self.assertEqual(state["approval"], {
            "approved": True, "reasons": [], "reviewed_head": self.reviewed,
            "base_updates": [
                {"head": head, "base": base} for head, base in updates],
            "not_carried": None,
        })
        return state

    def not_carried(self, commit: str | None, reason: str = "") -> dict:
        """The approval does not hold; ``commit`` is named with ``reason``,
        or nothing is when it is None."""
        state = self.f.status()
        found = dict(state["approval"])
        said = found.pop("not_carried")
        self.assertTrue(found.pop("reasons"))
        self.assertEqual(found, {
            "approved": False, "reviewed_head": None, "base_updates": []})
        if commit is None:
            self.assertIsNone(said)
        else:
            self.assertTrue(
                said.startswith(f"{commit} is no base update: "), said)
            self.assertIn(reason, said)
        self.merge(expected=4)
        return state

    # What carries over.

    def updates_until_the_merge(self, count: int, method: str) -> None:
        self.configure(merge_method=method)
        self.open()
        self.approve()
        self.seed(self.reviewed, ("unit", "passed"))
        self.assertEqual(self.entries(), [])
        updates = []
        for number in range(count):
            base = self.move(f"base{number}.py")
            self.assertEqual(self.entries(), [MOVED])
            self.assertIn("base branch moved", self.merge(expected=4)["error"])
            head = self.update()
            updates.append((head, base))
            state = self.carried(*updates)
            self.assertEqual(state["next_action"], "merge")
            self.assertEqual(state["budget"]["used"], 1)
            # Only the checks at the new head are missing.
            self.assertEqual(self.entries(), [
                {"kind": "ci_none", "flag": None}])
            self.assertIn(
                "no check was found", self.merge(expected=4)["error"])
            self.seed(head, ("unit", "passed"))
            self.assertEqual(self.entries(), [])
        result = self.merge()
        self.assertEqual(
            (result["merged"], result["moved_base"], result["head"],
             result["approved_head"], result["merged_head"]),
            (True, False, head, head, head))
        self.assertEqual(result["integration"], (
            "verified by ancestry" if method == "merge"
            else "verified by tree identity"))
        self.assertTrue(all(step["ok"] for step in result["cleanup"]))

    def test_one_update_keeps_the_approval_until_a_merge(self) -> None:
        self.updates_until_the_merge(1, "merge")

    def test_one_update_keeps_the_approval_until_a_squash(self) -> None:
        self.updates_until_the_merge(1, "squash")

    def test_updates_keep_the_approval_until_a_merge(self) -> None:
        self.updates_until_the_merge(3, "merge")

    def test_updates_keep_the_approval_until_a_squash(self) -> None:
        self.updates_until_the_merge(3, "squash")

    def test_an_approval_without_an_instruction_stays_approved(self) -> None:
        self.open()
        self.f.review("approved")
        base = self.move("base.py")
        head = self.update()
        self.assertEqual(
            self.carried((head, base))["next_action"], "approved")

    def test_a_hold_keeps_its_release(self) -> None:
        self.open()
        self.approve(hold="Item 3: rules.")
        self.seed(self.reviewed, ("unit", "passed"))
        self.move("base.py")
        # What the skill's checklist for an update tells apart by the flag.
        self.assertEqual(
            self.entries(), [{"kind": "merge_hold", "flag": None}, MOVED])
        self.f.decision(kind="hold-release")
        released = {"kind": "merge_hold", "flag": "--accept-merge-hold"}
        self.assertEqual(self.entries(), [released, MOVED])
        self.seed(self.update(), ("unit", "passed"))
        self.assertEqual(self.entries(), [released])
        self.assertIn("merge hold", self.merge(expected=4)["error"])
        self.assertTrue(self.merge("--accept-merge-hold")["merged"])

    def test_a_hold_can_be_released_after_the_update(self) -> None:
        self.open()
        self.approve(hold="Item 3: rules.")
        self.move("base.py")
        self.seed(self.update(), ("unit", "passed"))
        self.assertIn("hold-release", self.merge(
            "--accept-merge-hold", expected=4)["error"])
        self.f.decision(kind="hold-release")
        self.assertTrue(self.merge("--accept-merge-hold")["merged"])

    def test_an_update_made_on_the_forge_counts_in_the_worktree(self) -> None:
        f = self.f
        self.open()
        self.approve()
        base = self.move("base.py")
        head = self.update()
        f.git("reset", "--hard", self.reviewed, cwd=f.worktree)
        self.assertEqual(f.status()["next_action"], "push")
        self.not_carried(None)
        # With the review budget used up, that comes before the push.
        for extensions, action in ((1, "checkpoint"), (0, "needs_decision")):
            with self.subTest(automatic_review_extensions=extensions):
                self.configure(max_review_passes=1,
                               automatic_review_extensions=extensions)
                self.assertEqual(f.status()["next_action"], action)
        f.git("merge", "--ff-only", head, cwd=f.worktree)
        self.carried((head, base))

    # What is no base update.

    def test_every_other_head_needs_a_review(self) -> None:
        f, conflict = self.f, "conflict in Git's text merge"
        self.open()
        self.approve()
        base = self.move("base.py")
        later = self.move("example.py", "value = 9\n")
        f.git("switch", "-c", "side", base)
        (f.repo / "side.py").write_text("s = 1\n")
        f.git("add", "side.py")
        f.git("commit", "-m", "test: side")
        side = f.git("rev-parse", "HEAD")
        f.git("switch", "main")
        cwd = f.worktree

        def edited() -> str:
            f.git("merge", "--no-commit", "--no-ff", base, cwd=cwd)
            self.commit("base.py", "x = 2\n")
            return self.publish()

        def resolved() -> str:
            f.run(["git", "merge", later], cwd=cwd)
            self.commit("example.py", "value = 9\nsecond = 2\n")
            return self.publish()

        def three_parents() -> str:
            tree = f.git("merge-tree", "--write-tree", self.reviewed, base)
            made = f.git("commit-tree", tree, "-p", self.reviewed, "-p", base,
                         "-p", side, "-m", "test: three", cwd=cwd)
            f.git("reset", "--hard", made, cwd=cwd)
            return self.publish()

        def base_first() -> str:
            f.git("reset", "--hard", base, cwd=cwd)
            return self.update(self.reviewed)

        def ordinary() -> str:
            f.git("merge", "--no-edit", base, cwd=cwd)
            self.commit("more.py", "m = 1\n")
            return self.publish()

        def update_above_a_commit() -> str:
            self.commit("more.py", "m = 1\n")
            named = f.git("rev-parse", "HEAD", cwd=cwd)
            self.update(base)
            return named

        def replaced() -> str:
            f.git("commit", "--amend", "-m", "test: another", cwd=cwd)
            return self.publish()

        for shape, reason in (
            (edited, "differs from Git's text merge"),
            (resolved, conflict),
            (lambda: self.update(side), f"merges {side}, which is not on"),
            (three_parents, "it has 3 parents, not two"),
            (base_first, f"merges {self.reviewed}, which is not on"),
            (ordinary, "it has 1 parent, not two"),
            (update_above_a_commit, "it has 1 parent, not two"),
            (replaced, f"not contain the reviewed commit {self.reviewed}"),
        ):
            with self.subTest(shape=shape.__name__, reason=reason):
                f.git("reset", "--hard", self.reviewed, cwd=cwd)
                state = self.not_carried(shape(), reason)
                self.assertEqual(state["next_action"], "launch_review")
        # The base alone was in the way of none of them.
        f.git("reset", "--hard", self.reviewed, cwd=cwd)
        self.carried((self.update(base), base))

    def test_later_events_end_the_approval_at_an_update_too(self) -> None:
        f = self.f
        self.open()
        self.approve()
        base = self.move("base.py")
        head = self.update()
        self.carried((head, base))
        clean = f.read_model()

        def stop() -> None:
            f.cli("stop", "post", "--as", "implementer", "--pr", "1",
                  "--head", head, "--reason", "budget", "--body",
                  f.write("stop.md", "Stopped."))

        def dismissed() -> None:
            model = f.read_model()
            for review in model["prs"]["1"]["reviews"]:
                self.dismiss(review)
            f.save_model(model)

        for event, reason in (
            (stop, "a STOPPED comment is newer"),
            (lambda: f.decision(task="## Task\n\nAnother task.\n"),
             "Task was amended"),
            (dismissed, self.dismissed),
        ):
            with self.subTest(reason=reason):
                f.save_model(clean)
                event()
                state = self.not_carried(None)
                self.assertEqual(len(state["approval"]["reasons"]), 1)
                self.assertIn(reason, state["approval"]["reasons"][0])
        with self.subTest("the latest review asks for changes"):
            f.save_model(clean)
            f.review("changes_requested", [finding()], head=head, base=base)
            self.move("again.py")
            self.update()
            self.not_carried(None)

    def test_a_review_against_another_base_branch_does_not_count(self) -> None:
        f = self.f
        f.git("switch", "-c", "develop")
        f.base = self.move("unreleased.py")
        self.open()
        self.retarget("develop")
        self.approve()
        self.assertTrue(self.approval()["approved"])
        self.retarget("main")
        self.not_carried(None)
        f.git("switch", "main")
        self.move("base.py")
        self.update()
        self.assertEqual(self.not_carried(None)["reviews"], [])

    def test_a_base_branch_with_the_reviews_base_counts(self) -> None:
        # The accepted limit: a review does not record the branch's name.
        self.open()
        self.approve()
        self.f.git("switch", "-c", "release")
        base = self.move("release.py")
        self.retarget("release")
        self.assertEqual(self.entries()[0], MOVED)
        self.carried((self.update("release"), base))

    def retarget(self, branch: str) -> None:
        model = self.f.read_model()
        model["prs"]["1"]["base"]["ref"] = branch
        self.f.save_model(model)

    # The moved base and the checks at an update.

    def test_an_update_must_hold_the_base_tip(self) -> None:
        self.open()
        self.approve()
        older = self.move("older.py")
        tip = self.move("tip.py")
        self.assertEqual(self.entries()[0], MOVED)
        head = self.update(older)
        self.seed(head, ("unit", "passed"))
        self.carried((head, older))
        self.assertEqual(self.entries(), [MOVED])
        self.assertTrue(self.merge(expected=4)["error"].startswith(
            "error: base branch moved since the approving review; merge the"
            " base into the PR branch, or ask"))
        second = self.update()
        self.seed(second, ("unit", "passed"))
        self.carried((head, older), (second, tip))
        self.assertEqual(self.entries(), [])
        self.move("last.py")
        self.assertEqual(self.entries(), [MOVED])
        self.merge(expected=4)
        result = self.merge("--accept-moved-base")
        self.assertEqual((result["merged"], result["moved_base"]),
                         (True, True))

    def test_the_checks_at_the_update_decide(self) -> None:
        f, exception = self.f, "--accept-ci-exception"
        self.open()
        self.approve("--required-check", "unit")
        self.seed(self.reviewed, ("unit", "failed"))
        self.allow(self.reviewed)
        self.assertEqual(self.entries()[0]["flag"], exception)
        self.move("base.py")
        head = self.update()
        required = {"kind": "required_check", "name": "unit", "flag": None}
        for checks, expected in (
            ((), [{"kind": "ci_none", "flag": None},
                  {**required, "result": None}]),
            ((("unit", "pending"),), [
                {"kind": "ci_check", "name": "unit", "result": "pending",
                 "flag": None}]),
            ((("unit", "failed"),), [
                {"kind": "ci_check", "name": "unit", "result": "failed",
                 "flag": None}]),
            ((("unit", "skipped"), ("lint", "passed")), [
                {**required, "result": "skipped"}]),
        ):
            with self.subTest(checks=checks):
                self.seed(head, *checks)
                self.assertEqual(self.entries(), expected)
                self.merge(exception, expected=4)
        self.assertIsNone(f.status()["ci_exception"])
        self.allow(head)
        self.assertTrue(self.merge(exception)["merged"])

    def allow(self, head: str) -> None:
        f = self.f
        f.cli("decision", "post", "--as", "implementer", "--pr", "1",
              "--finding", "none", "--kind", "ci-exception",
              "--recommendation", "followed", "--head", head,
              "--ci-exception", f.write(
                  "exception.json", json.dumps(self.entries())),
              "--body", f.write("decision.md", "> Developer: merge it."))

    def test_an_accepted_local_pass_counts_only_where_reviewed(self) -> None:
        f, option = self.f, "--accept-local-ci"
        self.open()
        self.configure(local_ci={"wait_minutes": 1, "script": "example.py"})
        self.approve("--local-ci", "accepted, it covers the change")

        def waits_with_a_local_pass(head: str) -> list[object]:
            self.seed(head, ("unit", "pending"))
            model = f.read_model()
            model["prs"]["1"]["conversation"].append({
                "id": model["next_id"], "user": {"login": "developer"},
                "body": f"AGENT_SQUAD/0.5.0 LOCAL_CI head={head}"
                        " result=passed\n\ntext",
                "created_at": "2026-12-30T10:00:00Z"})
            model["next_id"] += 1
            f.save_model(model)
            state = f.status()
            self.assertEqual(state["local_ci"]["result"]["result"], "passed")
            return [entry["flag"] for entry in state["merge_blockers"]]

        self.assertEqual(waits_with_a_local_pass(self.reviewed), [option])
        base = self.move("base.py")
        head = self.update()
        self.assertEqual(waits_with_a_local_pass(head), [None])
        self.carried((head, base))
        self.merge(option, expected=4)

    def test_without_checks_no_approval_carries_over(self) -> None:
        self.configure(pr_checks="none")
        self.open()
        self.approve()
        self.carried()
        self.assertEqual(self.entries(), [])
        self.move("base.py")
        self.not_carried(self.update(), '"pr_checks": "none"')

    # A merge that the forge made.

    def forge_merge(self, method: str) -> None:
        f = self.f
        self.open()
        self.approve()
        base = self.move("base.py")
        head = self.update()
        with patch.dict(os.environ, f.env, clear=True):
            make_forge(load_initialized_repository(f.repo),
                       "implementer").merge(1, head, method)
        state = self.carried((head, base))
        self.assertEqual(
            (state["next_action"], state["target"]["head"]), ("merged", head))
        result = f.cli("pr", "cleanup", "--as", "implementer", "--pr", "1",
                       cwd=f.repo)
        self.assertEqual(
            (result["approved_head"], result["merged_head"],
             result["merged_outside_pr_merge"]), (self.reviewed, head, True))
        self.assertTrue(all(step["ok"] for step in result["cleanup"]))

    def test_an_update_that_the_forge_merged(self) -> None:
        self.forge_merge("merge")

    def test_an_update_that_the_forge_squashed(self) -> None:
        self.forge_merge("squash")

    # Git's defaults alone decide.

    def test_a_merge_that_only_a_driver_makes_clean(self) -> None:
        f = self.f
        union = "example.py merge=union\n"
        attributes = f.root / "attributes"
        attributes.write_text(union)
        places = {
            ".gitattributes": lambda: None,
            ".git/info/attributes": lambda: (
                f.repo / ".git/info/attributes").write_text(union),
            # The file that Git reads when GIT_CONFIG_GLOBAL is not set.
            "~/.gitconfig": lambda: (
                f.env.pop("GIT_CONFIG_GLOBAL"),
                (f.home / ".gitconfig").write_text(
                    "[merge]\n\tdefault = union\n")),
            "the user's setting": lambda: f.env.update(
                GIT_CONFIG_GLOBAL=f.write(
                    "user.gitconfig",
                    f"[core]\n\tattributesFile = {attributes}\n")),
            "the user's default file": lambda: shutil.copyfile(
                attributes, default),
            "merge.default": lambda: f.git("config", "merge.default", "union"),
            "GIT_CONFIG variables": lambda: f.env.update(
                GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="merge.default",
                GIT_CONFIG_VALUE_0="union"),
            # What `git -c` hands to the commands that it starts.
            "GIT_CONFIG_PARAMETERS": lambda: f.env.update(
                GIT_CONFIG_PARAMETERS="'merge.default'='union'"),
        }
        default = Path(f.env["XDG_CONFIG_HOME"]) / "git/attributes"
        default.parent.mkdir(parents=True)
        (f.repo / ".git/info").mkdir(exist_ok=True)
        self.open(**{".gitattributes": "tracked.py merge=union\n",
                     "tracked.py": "value = 1\n"})
        self.commit("tracked.py", "value = 1\nsecond = 2\n")
        self.reviewed = self.publish()
        self.approve()
        environment = dict(f.env)
        for place, enable in places.items():
            with self.subTest(place=place):
                f.git("reset", "--hard", f.base)
                f.git("reset", "--hard", self.reviewed, cwd=f.worktree)
                enable()
                self.move("tracked.py" if place == ".gitattributes"
                          else "example.py", "value = 1\nother = 7\n")
                # The driver works: this merge reports no conflict.
                self.not_carried(
                    self.update(), "without a conflict in Git's text merge")
                f.env.clear()
                f.env.update(environment)
                for path in (default, f.repo / ".git/info/attributes"):
                    path.unlink(missing_ok=True)
                f.run(["git", "config", "--unset", "merge.default"])

    def test_a_setting_that_makes_a_clean_merge_conflict(self) -> None:
        f = self.f
        self.open(**{"old.py": LINES})
        self.commit("old.py", LINES.replace("= 8", "= 80"))
        self.reviewed = self.publish()
        self.approve()
        f.git("mv", "old.py", "new.py")
        base = self.move("other.py")
        f.git("config", "merge.renames", "false")
        self.assertEqual(f.run(
            ["git", "merge-tree", "--write-tree", self.reviewed, base],
        ).returncode, 1)
        f.git("-c", "merge.renames=true", "merge", "--no-edit", base,
              cwd=f.worktree)
        self.carried((self.publish(), base))

    def test_an_attribute_that_forces_a_conflict(self) -> None:
        f = self.f
        ours = LINES.replace("= 8", "= 80")
        theirs = LINES.replace("= 0", "= 5")
        self.open(**{".gitattributes": "both.py -merge\n", "both.py": LINES})
        self.commit("both.py", ours)
        self.reviewed = self.publish()
        self.approve()
        base = self.move("both.py", theirs)
        for text, counts in (
            (ours, False), (theirs.replace("= 8", "= 80"), True),
        ):
            with self.subTest(counts=counts):
                f.git("reset", "--hard", self.reviewed, cwd=f.worktree)
                self.assertEqual(f.run(
                    ["git", "merge", base], cwd=f.worktree).returncode, 1)
                self.commit("both.py", text)
                head = self.publish()
                if counts:
                    self.carried((head, base))
                else:
                    self.not_carried(head, "its content differs")

    def test_replaced_commits_do_not_make_an_update(self) -> None:
        f = self.f
        self.open()
        self.approve()
        base = self.move("base.py")
        self.commit("more.py", "m = 1\n")
        head = self.publish()
        tree = f.git("merge-tree", "--write-tree", self.reviewed, base)
        f.git("replace", head, f.git(
            "commit-tree", tree, "-p", self.reviewed, "-p", base,
            "-m", "test: replacement"))
        self.assertIn(base, f.git("rev-list", "--parents", "-n", "1", head))
        self.not_carried(head, "it has 1 parent, not two")

    def replace(self, commit: str, *parents: str) -> None:
        """Show the local Git ``commit`` with other parents."""
        f = self.f
        f.git("replace", commit, f.git(
            "commit-tree", f"{commit}^{{tree}}", "-m", "test: replacement",
            *(word for parent in parents for word in ("-p", parent))))

    def test_a_replaced_update_does_not_hide_a_moved_base(self) -> None:
        f = self.f
        self.open()
        self.approve()
        base = self.move("base.py")
        head = self.update()
        self.seed(head, ("unit", "passed"))
        tip = self.move("tip.py")
        self.replace(head, self.reviewed, tip)
        self.assertEqual(f.git("merge-base", head, tip), tip)
        self.carried((head, base))
        self.assertEqual(self.entries(), [MOVED])
        self.assertFalse(self.merge(expected=4).get("merged"))

    def test_a_replaced_base_does_not_make_a_review_valid(self) -> None:
        f = self.f
        f.git("switch", "-c", "develop")
        f.base = self.move("unreleased.py")
        self.open()
        self.retarget("develop")
        self.approve()
        self.seed(self.reviewed, ("unit", "passed"))
        self.retarget("main")
        f.git("switch", "main")
        tip = self.move("base.py")
        self.replace(tip, f.base)
        self.assertEqual(f.git("merge-base", f.base, tip), f.base)
        self.assertEqual(self.not_carried(None)["reviews"], [])

    def test_status_leaves_the_repository_as_it_was(self) -> None:
        f = self.f
        self.open()
        self.approve()
        base = self.move("base.py")
        head = self.update()

        def files() -> set[Path]:
            return {path for path in (f.repo / ".git").rglob("*")
                    if path.is_file()}

        before = files()
        temporary = f.root / "temporary"
        temporary.mkdir()
        f.env["TMPDIR"] = str(temporary)
        self.carried((head, base))
        self.assertEqual(files() - before, set())
        self.assertEqual(list(temporary.iterdir()), [])

    def test_a_git_that_cannot_compute_the_merge(self) -> None:
        f = self.f
        self.open()
        self.approve()
        self.move("base.py")
        head = self.update()
        # A stand-in, not an older Git: it refuses the one command.
        real = shutil.which("git", path=f.env["PATH"])
        stand_in = f.bin / "git"
        for command, said, reason in (
            ("merge-tree", "usage: old git",
             "which needs Git 2.38 or later: usage: old git"),
            ("init", "usage: old git", "usage: old git"),
            ("rev-list", "usage: old git", "usage: old git"),
            ("rev-list", "", "git rev-list exited 129"),
        ):
            with self.subTest(command=command, said=said):
                stand_in.write_text(
                    '#!/bin/sh\nif [ "$1" = ' + command + " ]; then\n"
                    f'  printf "{said}" >&2; exit 129\nfi\n'
                    f'exec {shlex.quote(real)} "$@"\n')
                stand_in.chmod(0o755)
                state = self.not_carried(head, reason)
                self.assertEqual(state["next_action"], "launch_review")

    # The plain output.

    def test_the_plain_output_names_what_carried_over(self) -> None:
        f = self.f
        self.open()

        def lines() -> list[str]:
            done = f.run(["python3", "-m", "magi_squad", "status", "--pr",
                          "1"], cwd=f.worktree)
            self.assertEqual(done.returncode, 0, done.stderr)
            return [line for line in done.stdout.splitlines()
                    if line.startswith("Approval ")]

        self.assertEqual(lines(), [])
        self.approve()
        self.assertEqual(lines(), [])
        start = ("Approval carried over from the reviewed commit"
                 f" {self.reviewed} through ")
        self.move("one.py")
        self.update()
        self.assertEqual(lines(), [start + "1 base update."])
        self.move("two.py")
        self.update()
        self.assertEqual(lines(), [start + "2 base updates."])
        self.commit("more.py", "m = 1\n")
        head = self.publish()
        self.assertEqual(lines(), [
            f"Approval not carried over: {head} is no base update: it has 1"
            " parent, not two"])


class GitHubBaseUpdateTests(BaseUpdateContract, unittest.TestCase):
    def store(self, checks: tuple[tuple[str, str], ...]) -> object:
        return {"check_runs": [
            check_run(name, None, status="queued") if result == "pending"
            else check_run(name, CONCLUSIONS[result])
            for name, result in checks]}

    def dismiss(self, review: dict) -> None:
        review["state"] = "DISMISSED"


class ForgejoBaseUpdateTests(BaseUpdateContract, unittest.TestCase):
    fixture = ForgejoFixture
    dismissed = "latest review was dismissed on the forge"

    def store(self, checks: tuple[tuple[str, str], ...]) -> object:
        return [
            {**forgejo_status(name, CONCLUSIONS.get(result, result)),
             "description": "Waiting to run" if result == "pending" else ""}
            for name, result in checks]

    def dismiss(self, review: dict) -> None:
        review["dismissed"] = True


if __name__ == "__main__":
    unittest.main()
