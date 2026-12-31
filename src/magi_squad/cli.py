"""The PR-authoritative forge and Reviewer lifecycle commands."""

from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
from datetime import date
import json
import os
from pathlib import Path
import re
import shlex
import sys
import time

from . import __version__
from . import events
from .anchors import Anchor
from . import commands
from . import reviewer
from . import skills
from .conventions import (
    DISPOSITIONS, GENERAL_KINDS, RECOMMENDATIONS, SHA, VERIFICATIONS,
    merge_blockers, start_text,
)
from .doctor import diagnose
from .forge import make_forge, visible
from .herdr import COORDINATOR_EVENTS, HerdrClient
from .initialization import (
    MagiSquadError,
    GateError,
    RetainedError,
    decode_json,
    initialize_repository,
    load_initialized_repository,
)


def positive_argument(value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]*", value) is None:
        raise argparse.ArgumentTypeError(
            "must be a positive decimal integer without leading zeros"
        )
    return int(value)


def date_argument(value: str) -> str:
    """A calendar date written YYYY-MM-DD, kept as given (#198)."""
    match = re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", value)
    try:
        if match is None:
            raise ValueError
        date(*map(int, match.groups()))
    except ValueError:
        raise argparse.ArgumentTypeError(
            "must be a calendar date written YYYY-MM-DD"
        ) from None
    return value


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="magi-squad")
    root.add_argument("--version", action="version", version=__version__)
    groups = root.add_subparsers(dest="group", required=True)
    init = groups.add_parser("init")
    init.add_argument("--implementer-account", required=True)
    init.add_argument("--reviewer-account", required=True)
    init.add_argument(
        "--forge", choices=("github", "forgejo"), default="github",
    )
    for name in ("base-url", "implementer-token-file", "reviewer-token-file"):
        init.add_argument("--" + name)
    for name in ("owner", "repo", "base-branch", "pr-hold-label"):
        init.add_argument("--" + name)
    init.add_argument("--json", action="store_true")
    doctor = groups.add_parser("doctor")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--live-reviewer", action="store_true")

    def command(
        group: str, names: tuple[str, ...]
    ) -> dict[str, argparse.ArgumentParser]:
        parent = groups.add_parser(group)
        sub = parent.add_subparsers(dest="command", required=True)
        return {name: sub.add_parser(name) for name in names}

    def common(
        p: argparse.ArgumentParser,
        *,
        role: str | None = None,
        number: str | None = "pr",
        mutation: bool = False,
        named: bool = False,
    ) -> None:
        """``mutation`` marks a forge write, which names its role; ``named``
        requires --as for another reason."""
        p.set_defaults(forge_mutation=mutation)
        p.add_argument(
            "--as",
            dest="role",
            choices=[role] if role else ["implementer", "reviewer"],
            required=mutation or named,
        )
        if number:
            p.add_argument(
                "--" + number, type=positive_argument, required=True
            )
        p.add_argument("--json", action="store_true")

    issue = command("issue", (
        "view", "list", "comment", "create", "label", "start", "reassign",
    ))
    common(issue["view"], number="issue")
    common(issue["list"], number=None)
    issue["list"].add_argument("--milestone")
    issue["list"].add_argument("--label", action="append", default=[])
    issue["list"].add_argument(
        "--state", choices=("open", "closed", "all"), default="open",
    )
    common(
        issue["comment"], role="implementer", number="issue", mutation=True
    )
    issue["comment"].add_argument("--body", required=True)
    common(issue["create"], role="implementer", number=None, mutation=True)
    for name in ("title", "body"):
        issue["create"].add_argument("--" + name, required=True)
    for name in ("from-issue", "from-pr"):
        issue["create"].add_argument("--" + name, type=positive_argument)
    common(issue["label"], role="implementer", number="issue", mutation=True)
    for name in ("add", "remove"):
        issue["label"].add_argument("--" + name, action="append", default=[])
    # Both change what the Implementer owns, and neither writes to the forge,
    # except for a start with --merge and --body (#249).
    for name in ("start", "reassign"):
        common(issue[name], role="implementer", number="issue", named=True)
    issue["start"].add_argument("--branch", required=True)
    issue["start"].add_argument("--to")
    issue["start"].add_argument("--merge", choices=("approved", "developer"))
    issue["start"].add_argument("--body")
    issue["start"].add_argument("--accept-unfinished", action="store_true")
    issue["reassign"].add_argument("--to")
    inbox = groups.add_parser("inbox")
    common(inbox, number=None)
    inbox.add_argument("--implementer")
    inbox.add_argument("--wait-free", type=positive_argument)
    # No --as: neither touches the forge (#254).
    implementer = command("implementer", ("launch", "name"))
    launch = implementer["launch"]
    launch.usage = (
        "%(prog)s [-h] [--kind KIND] [--json] [-- AGENT_ARGUMENT ...]"
    )
    launch.description = (
        "Start an Implementer under a free name in this Herdr pane, once"
        " this command has ended. Only the Developer runs it. The exit code"
        " covers the checks before the start only: a start that fails prints"
        " one line in the pane."
    )
    launch.add_argument("--kind")
    # The same holds for the two that concern the Coordinator (#243).
    coordinator = command("coordinator", ("launch", "notify"))
    launch = coordinator["launch"]
    launch.usage = "%(prog)s [-h] [--json] [-- AGENT_ARGUMENT ...]"
    launch.description = (
        "Start the Coordinator, with the name and the kind of the"
        " configuration, in this Herdr pane, once this command has ended."
        " Only the Developer runs it. The exit code covers the checks before"
        " the start only: a start that fails prints one line in the pane."
    )
    notify = coordinator["notify"]
    notify.add_argument("--issue", type=positive_argument, required=True)
    notify.add_argument("--implementer", required=True)
    notify.add_argument("--event", choices=COORDINATOR_EVENTS, required=True)
    for p in (*implementer.values(), *coordinator.values()):
        p.add_argument("--json", action="store_true")
    skill = command("skill", ("install",))["install"]
    for name in ("claude", "codex", "force", "json"):
        skill.add_argument("--" + name, action="store_true")
    pr = command(
        "pr",
        ("head", "reviews", "checks", "rerun", "create", "report", "merge",
         "cleanup", "local-ci", "final-run"),
    )
    for name in ("head", "reviews", "checks"):
        common(pr[name])
    pr["checks"].add_argument("--wait", type=positive_argument)
    pr["checks"].add_argument("--merge-commit", action="store_true")
    pr["checks"].add_argument("--failed-logs", action="store_true")
    common(pr["rerun"], role="implementer", mutation=True)
    pr["rerun"].add_argument("--wait", type=positive_argument)
    pr["rerun"].add_argument("--merge-commit", action="store_true")
    common(pr["local-ci"], role="implementer", mutation=True)
    pr["local-ci"].add_argument("--check", action="store_true")
    common(pr["final-run"], role="implementer", mutation=True)
    common(pr["create"], role="implementer", number="issue", mutation=True)
    pr["create"].add_argument("--task")
    pr["create"].add_argument("--report", required=True)
    pr["create"].add_argument("--title")
    pr["create"].add_argument("--partial", action="store_true")
    common(pr["report"], role="implementer", mutation=True)
    pr["report"].add_argument("--report", required=True)
    common(pr["merge"], role="implementer", mutation=True)
    pr["merge"].add_argument("--accept-moved-base", action="store_true")
    pr["merge"].add_argument("--accept-merge-hold", action="store_true")
    pr["merge"].add_argument("--accept-ci-exception", action="store_true")
    pr["merge"].add_argument("--accept-local-ci", action="store_true")
    common(pr["cleanup"], role="implementer", mutation=True)
    review = command("review", ("post",))["post"]
    common(review, role="reviewer", mutation=True)
    for name in (
        "head", "base", "verdict", "summary", "verified-dispositions",
        "threads",
    ):
        review.add_argument("--" + name, required=True)
    for name in ("merge-hold", "standards", "spec", "evidence"):
        review.add_argument("--" + name)
    review.add_argument("--required-check", action="append", default=[])
    review.add_argument("--local-ci")
    review.add_argument("--resume", type=positive_argument)
    review.add_argument("--discard-draft", type=positive_argument)
    threads = command("thread", ("reply", "open", "resolve"))
    for name, p in threads.items():
        common(
            p, role="reviewer" if name == "resolve" else None, mutation=True
        )
        p.add_argument("--finding", required=True)
    threads["reply"].add_argument("--body", required=True)
    tag = threads["reply"].add_mutually_exclusive_group()
    tag.add_argument("--disposition", choices=DISPOSITIONS)
    tag.add_argument("--verification", choices=tuple(VERIFICATIONS))
    threads["reply"].add_argument("--sha")
    threads["reply"].add_argument("--decision", type=positive_argument)
    reason = threads["reply"].add_mutually_exclusive_group()
    reason.add_argument("--not-pursued", action="store_true")
    reason.add_argument("--deferred-to", type=positive_argument)
    threads["open"].add_argument("--path", required=True)
    threads["open"].add_argument(
        "--line", type=positive_argument, required=True
    )
    threads["open"].add_argument("--start-line", type=positive_argument)
    decision = command("decision", ("post",))["post"]
    common(decision, role="implementer", mutation=True)
    decision.add_argument("--finding", required=True)
    decision.add_argument("--budget", type=positive_argument)
    decision.add_argument("--task")
    decision.add_argument(
        "--merge-instruction", choices=("record", "withdraw")
    )
    decision.add_argument("--kind", choices=GENERAL_KINDS)
    decision.add_argument("--recommendation", choices=RECOMMENDATIONS)
    decision.add_argument("--head")
    decision.add_argument("--ci-exception")
    decision.add_argument("--body", required=True)
    extend = command("budget", ("extend",))["extend"]
    common(extend, role="implementer", mutation=True)
    extend.add_argument("--body", required=True)
    stop = command("stop", ("post",))["post"]
    common(stop, mutation=True)
    for name in ("head", "reason", "body"):
        stop.add_argument("--" + name, required=True)
    # A read that names its role: the forge sees whose request it is (#172).
    get = command("forge", ("get",))["get"]
    common(get, number=None, named=True)
    get.add_argument("path")
    get.add_argument("--output")
    status = groups.add_parser("status")
    common(status)
    worktrees = command("review-worktree", ("create", "remove"))
    for p in worktrees.values():
        common(p)
        p.add_argument("--head", required=True)
    reviewers = command("reviewer", ("launch", "adopt", "close"))
    for p in reviewers.values():
        common(p)
    reviewers["close"].add_argument("--head")
    handoffs = command("handoff", ("review-result", "stopped"))
    for p in handoffs.values():
        common(p)
        p.add_argument("--head", required=True)
    handoffs["review-result"].add_argument("--verdict", required=True)
    handoffs["stopped"].add_argument("--reason", required=True)
    # The one reader of the event store, for figures only (#198): no --as,
    # no PR or issue, and no forge.
    report = command("events", ("report",))["report"]
    report.add_argument("--all-projects", action="store_true")
    report.add_argument("--since", type=date_argument)
    report.add_argument("--until", type=date_argument)
    report.add_argument("--json", action="store_true")
    return root


def execute(
    args: argparse.Namespace, environment: dict[str, str] | None = None,
) -> dict:
    cwd = Path.cwd()
    if args.group == "skill":
        return skills.install(
            codex=args.codex, claude=args.claude, force=args.force
        )
    if args.group == "init":
        return initialize_repository(
            cwd,
            implementer_account=args.implementer_account,
            reviewer_account=args.reviewer_account,
            owner=args.owner,
            repo=args.repo,
            base_branch=args.base_branch,
            forge=args.forge,
            base_url=args.base_url,
            implementer_token_file=args.implementer_token_file,
            reviewer_token_file=args.reviewer_token_file,
            pr_hold_label=args.pr_hold_label,
        )
    # doctor reports invalid configuration as one of its prerequisite failures.
    if args.group == "doctor":
        return diagnose(cwd, live_reviewer=args.live_reviewer)
    if args.group == "events" and args.all_projects:
        return events.report(os.environ, None, args.since, args.until)
    if environment is None and (
        args.group, getattr(args, "command", None)
    ) in (("pr", "local-ci"), ("pr", "final-run")):
        from .local_ci import plain_git

        # Loading the repository already runs Git, in a checkout of the
        # change when the command is called there.
        with plain_git(cwd) as environment:
            return execute(args, environment)
    repository = load_initialized_repository(cwd)
    if args.group == "implementer":
        if args.command == "name":
            from .owners import own_name

            return own_name(repository)
        from .implementers import launch

        return launch(repository, args.kind, args.agent_arguments)
    if args.group == "coordinator":
        from . import coordinator

        if args.command == "launch":
            return coordinator.launch(repository, args.agent_arguments)
        return coordinator.notify(
            repository, args.issue, args.implementer, args.event)
    if args.group == "events":
        assert repository.configuration is not None
        return events.report(
            os.environ, events.project_id(repository.configuration.forge),
            args.since, args.until,
        )
    role = args.role or repository.default_role()
    forge = make_forge(repository, role)
    key = (args.group, getattr(args, "command", None))
    if key == ("thread", "resolve") and not forge.can_resolve_threads:
        raise MagiSquadError("thread resolve is not supported on this forge")
    # An assignment posts its START comment (#249).
    if not forge.can_mutate and (
        getattr(args, "forge_mutation", False)
        or key == ("issue", "start") and args.merge is not None
    ):
        raise MagiSquadError(forge.mutation_unavailable_message)
    if args.group == "review-worktree":
        worktree = reviewer.ReviewWorktree.for_pr(
            repository, args.pr, args.head
        )
        return (
            worktree.create()
            if args.command == "create"
            else worktree.remove()
        )
    if key == ("reviewer", "launch"):
        return reviewer.launch(repository, forge, args.pr)
    if key == ("reviewer", "adopt"):
        return reviewer.adopt(repository, forge, args.pr)
    if key == ("reviewer", "close"):
        worktree = reviewer.ReviewWorktree.for_pr(
            repository, args.pr, args.head or forge.pr(args.pr).head
        )
        return reviewer.close_reviewer(
            worktree, HerdrClient(repository.primary, repository=repository)
        )
    if args.group == "handoff":
        return reviewer.handoff(
            repository,
            forge,
            args.pr,
            args.head,
            verdict=getattr(args, "verdict", None),
            reason=getattr(args, "reason", None),
        )
    if key == ("forge", "get"):
        return commands.forge_get(repository, forge, args.path, args.output)
    if key == ("issue", "view"):
        return commands.view_issue(repository, forge, args.issue)
    if key == ("issue", "list"):
        return commands.list_issues(
            forge, args.milestone, args.label, args.state
        )
    if key == ("issue", "comment"):
        return commands.comment_issue(
            forge, args.issue, commands.read_file(args.body)
        )
    if key == ("issue", "create"):
        return commands.create_issue(
            forge,
            args.title,
            commands.read_file(args.body),
            from_issue=args.from_issue,
            from_pr=args.from_pr,
        )
    if key == ("issue", "label"):
        return commands.label_issue(forge, args.issue, args.add, args.remove)
    if key == ("issue", "start"):
        from .owners import Assignment, start_issue

        return start_issue(
            repository, forge, args.issue, args.branch, args.to,
            accept_unfinished=args.accept_unfinished,
            assignment=None if args.merge is None else Assignment(
                args.merge,
                start_text(commands.note_prose(
                    commands.read_file(args.body), "issue start", "START")),
                shlex.join([
                    "magi-squad", "issue", "start", "--as", "implementer",
                    "--issue", str(args.issue), "--branch", args.branch,
                    "--to", args.to, "--merge", args.merge,
                    # Apart, a name with a leading dash reads as an option.
                    *((f"--body={args.body}",) if args.body.startswith("-")
                      else ("--body", args.body)),
                    *(("--accept-unfinished",) if args.accept_unfinished
                      else ()),
                ]),
            ),
        )
    if args.group == "inbox":
        from .inbox import inbox

        return inbox(repository, forge, args.implementer, args.wait_free)
    if key == ("issue", "reassign"):
        from .owners import reassign_issue

        return reassign_issue(repository, args.issue, args.to)
    if key == ("pr", "create"):
        return commands.create_pr(
            repository,
            forge,
            args.issue,
            commands.read_file(args.task) if args.task else None,
            commands.read_file(args.report),
            args.title,
            partial=args.partial,
            rerun=shlex.join([
                "magi-squad", "pr", "create", "--as", "implementer",
                "--issue", str(args.issue),
                *(("--task", args.task) if args.task else ()),
                *(("--partial",) if args.partial else ()),
                "--report", args.report,
                *(("--title", args.title) if args.title is not None else ()),
            ]),
        )
    if key == ("pr", "report"):
        return commands.report_pr(
            forge, args.pr, commands.read_file(args.report)
        )
    if key == ("pr", "merge"):
        from .merging import merge_pr

        return merge_pr(
            repository, forge, args.pr,
            accept_moved_base=args.accept_moved_base,
            accept_merge_hold=args.accept_merge_hold,
            accept_ci_exception=args.accept_ci_exception,
            accept_local_ci=args.accept_local_ci,
        )
    if key == ("pr", "cleanup"):
        from .merging import cleanup_pr

        return cleanup_pr(repository, forge, args.pr)
    if key == ("review", "post"):
        sections = {
            "Summary": args.summary,
            "Verified dispositions": args.verified_dispositions,
            "Merge hold": args.merge_hold,
            "Standards": args.standards,
            "Spec": args.spec,
            "Evidence": args.evidence,
        }
        return commands.post_review(
            repository,
            forge,
            args.pr,
            args.head,
            args.base,
            args.verdict,
            {
                name: commands.read_file(path)
                for name, path in sections.items()
                if path is not None
            },
            decode_json(commands.read_file(args.threads)),
            args.resume,
            args.discard_draft,
            required_checks=args.required_check,
            local_ci=args.local_ci,
        )
    if key == ("thread", "reply"):
        return commands.reply_thread(
            repository,
            forge,
            args.pr,
            args.finding,
            commands.read_file(args.body),
            disposition=args.disposition,
            sha=args.sha,
            decision=args.decision,
            not_pursued=args.not_pursued,
            deferred_to=args.deferred_to,
            verification=args.verification,
        )
    if key == ("thread", "open"):
        return commands.open_thread(
            repository,
            forge,
            args.pr,
            args.finding,
            Anchor(args.path, args.line, args.start_line),
        )
    if key == ("thread", "resolve"):
        return commands.resolve_thread(
            repository, forge, args.pr, args.finding
        )
    if key == ("decision", "post"):
        return commands.post_decision(
            repository,
            forge,
            args.pr,
            args.finding,
            commands.read_file(args.body),
            args.budget,
            commands.read_file(args.task) if args.task else None,
            args.merge_instruction,
            args.kind,
            args.recommendation,
            args.head,
            commands.read_file(args.ci_exception)
            if args.ci_exception is not None else None,
        )
    if key == ("budget", "extend"):
        return commands.extend_budget(
            repository, forge, args.pr, commands.read_file(args.body)
        )
    if key == ("stop", "post"):
        return commands.post_stop(
            forge,
            args.pr,
            args.head,
            args.reason,
            commands.read_file(args.body),
        )
    if key == ("pr", "rerun"):
        # Like `pr checks`: no fetch and no Herdr read (#203).
        return commands.pr_rerun(
            forge, args.pr, args.wait, merge_commit=args.merge_commit,
        )
    if key == ("pr", "local-ci"):
        from .local_ci import pr_local_ci

        return pr_local_ci(
            repository, forge, args.pr, environment, check=args.check,
        )
    if key == ("pr", "final-run"):
        from .final_run import pr_final_run

        return pr_final_run(repository, forge, args.pr, environment)
    if key == ("pr", "checks"):
        # Only the PR record and its checks: no fetch and no Herdr read.
        return commands.pr_checks(
            forge, args.pr, args.wait, merge_commit=args.merge_commit,
            failed_logs=args.failed_logs,
        )
    # Of these three only status reads CI, in the same read where it can.
    report_ci = key not in (("pr", "head"), ("pr", "reviews"))
    snapshot = forge.snapshot(args.pr, with_checks=report_ci)
    state = commands.state_for(
        repository,
        snapshot,
        include_reviewer=args.group == "status",
    )
    if key == ("pr", "head"):
        return {
            **state["target"],
            **{k: state["pr"][k] for k in ("state", "merged", "merge_commit")},
        }
    if key == ("pr", "reviews"):
        return {
            "reviews": state["reviews"],
            "diagnostics": state["diagnostics"],
        }
    from .owners import reported_pr_owner

    # Reported beside the derived state; of its fields only merge_blockers
    # depends on ci (§7.9).
    ci = commands.head_ci(forge, snapshot, state)
    blockers = merge_blockers(state, ci, repository.configuration.pr_checks)
    # The flag of the final run's entry says what this one is for (#273).
    del state["final_run_permitted"]
    return {
        **state,
        "merge_blockers": blockers,
        "ci": ci, "implementer": reported_pr_owner(repository, args.pr),
        "coordinator": repository.configuration.coordinator_name,
    }


def one_line(text: str) -> str:
    """Forge text for one plain-text line: no control character, no break.

    A character the output's encoding cannot hold, such as ``é`` on an
    ASCII pipe, is shown as a backslash escape rather than ending the
    command (REV-13).
    """
    shown = visible(text).replace("\n", "\\x0a")
    encoding = sys.stdout.encoding or "utf-8"
    return shown.encode(encoding, "backslashreplace").decode(encoding)


def implementer_lines(command: str, result: dict) -> list[str]:
    """The plain output of ``implementer launch`` and ``implementer name``."""
    if command == "launch":
        return [
            f'The Implementer starts in this pane, {result["pane"]} of the'
            f' Herdr session {one_line(result["session"])}, with the kind'
            f' {result["kind"]}.',
            *(f"The Herdr session {one_line(name)} could not be read."
              for name in result["unread_sessions"]),
        ]

    def where(entry: dict) -> str:
        return (f'PR #{entry["pr"]}' if entry["pr"] else "no PR") + (
            f', {one_line(entry["worktree"])}')

    lines = [result["implementer"], *(
        f'Issue #{entry["issue"]} is unfinished and yours: {where(entry)}'
        for entry in result["own_unfinished"]
    )]
    left = result["left_unfinished"]
    if left is None:
        return [*lines, (
            "Unfinished issues whose owner is gone are not known, because a"
            " Herdr session or an agent's working directory could not be"
            " read."
        )]
    return [*lines, *(
        f'Issue #{entry["issue"]} is unfinished and its owner'
        f' {one_line(entry["implementer"])} is gone: {where(entry)}'
        for entry in left
    )]


def plain_result(result: dict) -> dict:
    """What ``status`` and ``issue view`` print without ``--json``: a
    repository without a Coordinator reads nothing about one (#243)."""
    return {key: value for key, value in result.items()
            if key != "coordinator" or value is not None}


def coordinator_lines(command: str, result: dict) -> list[str]:
    """The plain output of ``coordinator launch`` and ``notify`` (#243)."""
    if command == "launch":
        return [
            f'The Coordinator {result["coordinator"]} starts in this pane,'
            f' {result["pane"]} of the Herdr session'
            f' {one_line(result["session"])}, with the kind'
            f' {result["kind"]}.',
            *('A Coordinator may already run in the Herdr session'
              f' {one_line(unread["session"])}, which could not be read:'
              f' {one_line(unread["reason"])}'
              for unread in result["unread_sessions"]),
        ]
    if result["sent"]:
        return [f'Sent to the Coordinator {result["coordinator"]}:'
                f' {result["message"]}']
    return [f'Nothing was sent: {one_line(result["reason"])}.']


def inbox_lines(result: dict) -> list[str]:
    """The plain output of ``inbox``: one line for each Implementer, and one
    below it for each of its unfinished issues."""
    lines = []
    for entry in result["implementers"]:
        name = one_line(entry["implementer"])
        lines.append(f'{name}: {entry["state"] or "no agent seen"}'
                     + (", free" if entry["free"] else ""))
        for issue in entry["issues"]:
            if issue["error"] is not None:
                says = f'could not be read: {one_line(issue["error"])}'
            elif issue["waits_for"] is None:
                says = ("not known who acts next, because a Reviewer may be"
                        " at work")
            else:
                says = f'waits for the {issue["waits_for"].capitalize()}'
            if issue["next_action"] is not None:
                says = f'{issue["next_action"]}, {says}'
            if issue["check_pane"]:
                says += f"; look at the pane of {name}"
            lines.append(
                f'  Issue #{issue["issue"]}, '
                + (f'PR #{issue["pr"]}' if issue["pr"] else "no PR")
                + f', {one_line(issue["worktree"])}: {says}')
    if not lines:
        lines.append("No Implementer was found, and no unfinished issue.")
    return lines + [
        (f'The Herdr session {one_line(unread["session"])} could not be read:'
         if unread["session"] is not None
         else "The Herdr sessions could not be listed:")
        + f' {one_line(unread["reason"])}'
        for unread in result["unread_sessions"]
    ]


def reply_option_error(args: argparse.Namespace) -> str | None:
    """Refuse option combinations before any forge call."""
    if args.disposition and args.role != "implementer":
        return "--disposition requires --as implementer"
    if args.verification and args.role != "reviewer":
        return "--verification requires --as reviewer"
    if args.disposition == "fixed" and args.sha is None:
        return "--disposition fixed requires --sha <full-sha>"
    if args.disposition != "fixed" and args.sha is not None:
        return "--sha requires --disposition fixed"
    if args.sha is not None and re.fullmatch(SHA, args.sha) is None:
        return "--sha must be a full lowercase commit SHA"
    if args.disposition == "decided" and args.decision is None:
        return "--disposition decided requires --decision <id>"
    if args.disposition != "decided" and args.decision is not None:
        return "--decision requires --disposition decided"
    if args.disposition != "rejected" and (
        args.not_pursued or args.deferred_to is not None
    ):
        return "--not-pursued and --deferred-to require --disposition rejected"
    return None


def json_default(value: object) -> object:
    if is_dataclass(value):
        return asdict(value)
    raise TypeError(f"cannot encode {type(value).__name__}")


def split_agent_arguments(
    arguments: list[str],
) -> tuple[list[str], tuple[str, ...]]:
    """Take what follows ``--`` in ``implementer launch`` and ``coordinator
    launch`` off the command line. It goes to the agent as it is, so argparse
    never sees it: argparse would drop a second ``--`` or, without the first,
    take a stray word for an agent argument (#254)."""
    if arguments[:2] not in (
        ["implementer", "launch"], ["coordinator", "launch"],
    ) or "--" not in arguments:
        return arguments, ()
    end = arguments.index("--")
    return arguments[:end], tuple(arguments[end + 1:])


def main(argv: list[str] | None = None) -> int:
    """Run one command and record its event (docs/events.md)."""
    started = time.monotonic()
    events.forget()
    root = parser()
    arguments, agent_arguments = split_agent_arguments(
        sys.argv[1:] if argv is None else list(argv))
    args = None
    exit_code = 1
    try:
        args = root.parse_args(arguments)
        args.agent_arguments = agent_arguments
        exit_code = run(root, args)
        return exit_code
    except SystemExit as stop:
        exit_code = (
            stop.code if isinstance(stop.code, int)
            else 0 if stop.code is None else 1
        )
        raise
    except KeyboardInterrupt:
        exit_code = 130
        raise
    finally:
        # --help and --version exit 0 before any command is reached.
        if args is not None or exit_code != 0:
            events.record(root, arguments, args, exit_code, started)


def run(root: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    if args.group == "init" and args.forge == "forgejo":
        for name in (
            "base_url", "implementer_token_file", "reviewer_token_file",
        ):
            if getattr(args, name) is None:
                root.error(
                    "--forge forgejo requires --" + name.replace("_", "-"),
                )
    if (args.group, getattr(args, "command", None)) == ("thread", "reply"):
        error = reply_option_error(args)
        if error:
            root.error(error)
    if (args.group, getattr(args, "command", None)) == ("pr", "create") and (
        args.partial and args.task is None
    ):
        # A partial delivery needs a drafted, approved Task for its stage.
        root.error("--partial requires --task")
    if (args.group, getattr(args, "command", None)) == ("issue", "label") and (
        not args.add and not args.remove
    ):
        root.error("issue label requires --add or --remove")
    if (args.group, getattr(args, "command", None)) == ("issue", "start") and (
        (args.merge is None) != (args.body is None)
        or args.merge is not None and args.to is None
    ):
        root.error("--merge and --body go together and require --to")
    try:
        result = execute(args)
        if args.json:
            print(json.dumps(result, default=json_default))
        elif (args.group, getattr(args, "command", None)) == ("forge", "get"):
            if "text" in result:
                # The answer unchanged but for the control characters made
                # visible, with no newline added (#172).
                sys.stdout.flush()
                sys.stdout.buffer.write(result["text"].encode("utf-8"))
            else:
                print(
                    f'Wrote {result["bytes"]} bytes ('
                    + (", ".join(result["content_types"]) or "no content type")
                    + f') to {one_line(result["output"])}.'
                )
        elif args.group == "status":
            print(result["next_action"] + ": " + "; ".join(result["reasons"]))
            if result["current_review_unacted"]:
                review = result["current_review_unacted"]
                print(
                    "Current review awaiting Implementer action:"
                    f' {review["id"]} {review["verdict"]} at {review["head"]}'
                )
            if result["closing_pass"]:
                closing = result["closing_pass"]
                print(
                    "Closing pass in force: decision"
                    f' {closing["id"]} by {one_line(closing["author"])} at'
                    f' {one_line(closing["created_at"])}'
                )
            deferred = [
                f["finding"] for f in result["findings"] if f["deferred"]
            ]
            if deferred:
                print("Deferred findings: " + ", ".join(deferred))
            approval = result["approval"]
            if approval["base_updates"]:
                count = len(approval["base_updates"])
                print(
                    "Approval carried over from the reviewed commit"
                    f' {approval["reviewed_head"]} through {count} base'
                    f' update{"s" * (count != 1)}.'
                )
            if approval["not_carried"]:
                print("Approval not carried over: "
                      + one_line(approval["not_carried"]))
            if approval["approved"]:
                for entry in result["merge_blockers"]:
                    print(
                        "Merge blocker: " + one_line(entry["message"])
                        + (f' [{entry["flag"]}]' if entry["flag"] else "")
                    )
            print(json.dumps(
                plain_result(result), indent=2, default=json_default))
        elif args.group == "events":
            for line in events.report_lines(result):
                print(line)
            print(json.dumps(result, indent=2, default=json_default))
        elif args.group == "implementer":
            for line in implementer_lines(args.command, result):
                print(line)
        elif args.group == "coordinator":
            for line in coordinator_lines(args.command, result):
                print(line)
        elif args.group == "inbox":
            for line in inbox_lines(result):
                print(line)
        elif args.group == "doctor":
            for d in result["diagnostics"]:
                print(f'{d["severity"].upper()} {d["check"]}: {d["detail"]}')
        elif (args.group, getattr(args, "command", None)) == (
            "issue", "view",
        ):
            for c in result["comments"]:
                if c["agent_note"]:
                    print(
                        f'Comment {c["id"]} by {c["author"]} is an'
                        " Implementer agent note, not a Developer comment."
                    )
                if c["agent_start"]:
                    print(
                        f'Comment {c["id"]} by {c["author"]} is the START of'
                        " an assigned issue, not a Developer comment."
                    )
            print(json.dumps(
                plain_result(result), indent=2, default=json_default))
        elif (args.group, getattr(args, "command", None)) == (
            "pr", "checks",
        ):
            place = "merge commit " if args.merge_commit else ""
            print(
                f'CI {result["summary"]}: {len(result["checks"])} checks at'
                f' {place}{result["head"]}'
            )
            if result["unfinished_runs"]:
                # Forge text: GitHub may add a status value (#169).
                print("Workflow runs not completed: " + ", ".join(
                    f'{run["id"]} ({one_line(run["status"])})'
                    for run in result["unfinished_runs"]
                ))
            if result.get("head_changed"):
                print("The PR head changed; stopped waiting.")
            elif result.get("timed_out"):
                print(
                    f'Stopped waiting after {result["waited_seconds"]}'
                    " seconds; checks are not final."
                )
            for check in result["checks"]:
                if "log" not in check:
                    continue
                # Forge text: a posted status may name itself anything.
                name = one_line(check["name"])
                log = check["log"]
                if log is None:
                    print(
                        f'No log for {name}: {one_line(check["log_reason"])}'
                    )
                    continue
                print(
                    f'Log of {name} (job {log["job_id"]}),'
                    f' {len(log["lines"])} of {log["total_lines"]} lines:'
                )
                for line in log["lines"]:
                    print("    " + one_line(line))
            print(json.dumps(result, indent=2, default=json_default))
        elif (args.group, getattr(args, "command", None)) == (
            "pr", "rerun",
        ):
            place = "merge commit " if args.merge_commit else ""
            print(f"Rerun at {place}{result['head']}: " + ", ".join(
                f"{run['id']} now at attempt {run['attempt']}"
                for run in result["reruns"]
            ) + ".")
        elif (args.group, getattr(args, "command", None)) in (
            ("pr", "local-ci"), ("pr", "final-run"),
        ):
            local = args.command == "local-ci"
            if local and args.check:
                print(f"A local CI run at {result['head']} is "
                      + ("possible." if result["eligible"]
                         else "not possible:"))
                for reason in result["reasons"]:
                    print(f"- {reason['kind']}:"
                          f" {one_line(reason['message'])}")
            else:
                print(f"{'Local CI' if local else 'Final run'}"
                      f" {result['result']} at {result['head']}:"
                      f" comment {result['comment']['id']}, log"
                      f" {one_line(result['log']['path'])}")
                if result["checkout_left"] is not None:
                    print(one_line(result["checkout_left"]))
        elif (args.group, getattr(args, "command", None)) == (
            "issue", "list",
        ):
            count = len(result["issues"])
            print(f'{count} {"issue" if count == 1 else "issues"} listed.')
            print(json.dumps(result, indent=2, default=json_default))
        elif (args.group, getattr(args, "command", None)) == (
            "issue", "create",
        ):
            print(f'Created issue #{result["issue"]} for triage.')
            print(json.dumps(result, indent=2, default=json_default))
        elif (args.group, getattr(args, "command", None)) == (
            "issue", "start",
        ):
            # Without a base, this run only finished an earlier start.
            print(f'Issue #{result["issue"]} '
                  + ("started for" if result["base"] is not None
                     else "had started already for")
                  + f' {result["implementer"]} in'
                  f' {one_line(result["worktree"])}.')
            if result["blockers_shown"] is False:
                print("The forge did not show which issues block it.")
            if "assignment" in result:
                given = result["assignment"]
                print(f'START comment {given["comment"]} with'
                      f' merge={given["merge"]} was '
                      + ("posted" if given["posted"] else "there already")
                      + (", /clear was sent," if given["cleared"]
                         else ", /clear was not sent,")
                      + " and the line that starts the issue was sent.")
            print(json.dumps(result, indent=2, default=json_default))
        elif (args.group, getattr(args, "command", None)) == (
            "issue", "label",
        ):
            changes = [f"added {name}" for name in result["added"]] + [
                f"removed {name}" for name in result["removed"]
            ]
            print(f'Issue #{result["issue"]}: '
                  + ("; ".join(changes) or "no label changed") + ".")
            print(json.dumps(result, indent=2, default=json_default))
        else:
            print(json.dumps(result, indent=2, default=json_default))
        return result.get(
            "exit_code",
            1 if args.group == "doctor" and not result["ok"] else 0,
        )
    except (MagiSquadError, OSError, ValueError) as error:
        text = str(error)
        if (args.group, getattr(args, "command", None)) in (
            ("pr", "rerun"), ("pr", "local-ci"), ("pr", "final-run"),
            ("issue", "start"), ("pr", "merge"), ("decision", "post"),
        ):
            # Any error of these commands may carry forge text: show its
            # control characters, whatever the kind of error (REV-5 of
            # PR #213).
            text = visible(text)
        print("error: " + " ".join(text.splitlines()), file=sys.stderr)
        return (
            4
            if isinstance(error, GateError)
            else 3 if isinstance(error, RetainedError) else 1
        )


if __name__ == "__main__":
    raise SystemExit(main())
