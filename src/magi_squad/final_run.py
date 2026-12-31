"""The run of a script after the approval, which ``pr merge`` requires (#273).

`pr final-run` runs the script of `final_run` on a clean checkout of the
approved head and records its start and its result as two comments. It works
as `pr local-ci` does, with the same lock and the same checkout.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .commands import head_ci, state_for, workflow_paths
from .conventions import FINAL_RUN, merge_blockers, render_line
from .forge import Forge, shown
from .initialization import GateError, MagiSquadError, Repository
from .local_ci import (
    CHECKOUT_NAME, Checkout, Reason, already_running, is_executable,
    kept_text, lock_is_held, post_comment, post_result, read_log,
    run_in_checkout, run_lines, run_result, system_text, take_lock,
)
from .merging import owned_implementation


def pr_final_run(
    repository: Repository, forge: Forge, number: int,
    environment: dict[str, str],
) -> dict:
    """Run the configured script at the approved head and post its result.

    The caller is in ``plain_git``, which gives the script's ``environment``.
    """
    scratch = Path(workflow_paths(repository, pr=number)["scratch"])
    if repository.configuration.final_run is None:
        refuse([Reason(
            "not_configured", "the configuration has no final_run")])
    reasons = refusals(repository, forge, number)[1]
    if lock_is_held(scratch):
        reasons.append(already_running(number))
    refuse(reasons)
    if scratch.is_symlink():
        raise MagiSquadError(f"scratch directory is a symlink: {scratch}")
    scratch.mkdir(parents=True, exist_ok=True)
    lock = take_lock(scratch)
    if lock is None:
        refuse([already_running(number)])
    try:
        # Another run may have ended since the first read.
        head, reasons = refusals(repository, forge, number)
        refuse(reasons)
        return run_locked(
            repository, forge, number, head,
            Checkout(scratch / CHECKOUT_NAME, repository.primary, lock),
            environment,
        )
    finally:
        os.close(lock)


def refuse(reasons: list[Reason]) -> None:
    if reasons:
        raise GateError("no final run: " + "; ".join(
            f"{reason.kind}: {reason.message}" for reason in reasons))


def refusals(
    repository: Repository, forge: Forge, number: int,
) -> tuple[str, list[Reason]]:
    """The head, and every reason against a run there, in the order of spec
    §10.2's table, but for a run that is going."""
    script = repository.configuration.final_run.script
    snapshot = forge.snapshot(number, with_checks=True)
    if snapshot.pr.number != number:
        raise MagiSquadError(
            f"the forge answered with pull request #{snapshot.pr.number}"
            f" instead of #{number}"
        )
    state = state_for(repository, snapshot)
    head, run = state["target"]["head"], state["final_run"]
    found = []
    try:
        owned_implementation(
            repository, number, snapshot.pr.head_branch, head)
    except MagiSquadError as error:
        found.append(Reason("not_own_pr", str(error)))
    blockers = [
        entry["message"] for entry in merge_blockers(
            state, head_ci(forge, snapshot, state),
            repository.configuration.pr_checks)
        if entry["flag"] is None
        and entry["kind"] not in ("final_run", "merge_hold", "base_moved")
    ]
    if blockers:
        found.append(Reason("merge_blocked", "; ".join(blockers)))
    if run["needed"] is False:
        found.append(Reason(
            "not_needed", f"the change at {head} needs no final run"))
    elif run["result"] == "passed":
        found.append(Reason(
            "already_passed",
            f'the final run passed at {run["record"]["head"]} (comment'
            f' {run["record"]["id"]})'))
    elif run["result"] == "failed" and not run["another_run_allowed"]:
        found.append(Reason(
            "not_allowed",
            f'the final run failed at {run["record"]["head"]} (comment'
            f' {run["record"]["id"]}), and no newer final-run decision allows'
            " another one"))
    if not is_executable(repository.root, head, script):
        found.append(Reason(
            "script_missing",
            f"{shown(script)} is not a regular, executable file of"
            f" {head}"))
    return head, found


def run_locked(
    repository: Repository, forge: Forge, number: int, head: str,
    checkout: Checkout, environment: dict[str, str],
) -> dict:
    """Post the start, run the script in a new checkout, and post its
    result; the caller holds the lock."""
    account = repository.configuration.implementer.forge_account
    script = repository.configuration.final_run.script

    def body(result: str, *lines: str) -> str:
        return "\n".join((
            render_line("final_run", head=head, result=result), "",
            FINAL_RUN + json.dumps({"script": script}), "", *lines,
        ))

    def announce() -> None:
        try:
            post_comment(forge, number, account, body(
                "started",
                f"The final run starts on a clean checkout of {head}."))
        except MagiSquadError as error:
            raise MagiSquadError(
                "the forge did not confirm the comment with the start, so"
                " the comment may exist, and the script did not run:"
                f" {error}"
            ) from None

    run, problem = run_in_checkout(
        checkout, head, script, environment, "final-run", announce)
    kept = kept_text(run, problem)
    try:
        log = read_log(run.log)
    except OSError as error:
        raise MagiSquadError(
            f"no result was posted, because the log could not be read"
            f" ({kept}): {error}") from None
    system = system_text()
    # Also when the head has moved or the pull request was closed meanwhile:
    # a push during a failing run must not hide the failure.
    comment = post_result(forge, number, account, body(
        run.result, f"The final run {run.result} on a clean checkout of"
        f" {head}.", "", *run_lines(script, system, run, log)), kept)
    return run_result(
        head, script, system, run, log, comment, problem)
