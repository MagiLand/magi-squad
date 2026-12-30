"""The Implementer that owns an issue or a pull request, and the commands
that set or show it: ``issue start``, which can also assign an issue to
another Implementer, ``issue reassign``, and ``implementer name`` (spec §5.2,
§8.11, #128, #254, #249)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from .conventions import order, read_start, render_line, start_text
from .forge import Evidence, Forge
from .herdr import (
    CallerUnknownError,
    FRESH_SESSION,
    HerdrAgent,
    HerdrClient,
    HerdrSession,
    not_running,
    runs,
    start_line,
)
from .initialization import (
    GateError,
    MagiSquadError,
    Repository,
    RetainedError,
    Worktree,
    git_output,
    list_worktrees,
    run_git,
)
from .merging import (
    checkout_identity,
    entry_remains,
    implementation_records,
    linked_record,
    named_implementations,
    new_implementation,
    ownership_lock,
    read_implementation,
    write_implementation,
)


class UnfinishedIssue(TypedDict):
    """A started issue whose worktree is still there."""

    issue: int
    # Null while the issue has no pull request.
    pr: int | None
    worktree: str


class OwnedIssue(UnfinishedIssue):
    """An unfinished issue together with the Implementer that owns it."""

    implementer: str


def issue_worktree(repository: Repository, issue: int) -> Path:
    root = repository.resolve_root(repository.configuration.worktree_root)
    return root / f"issue-{issue}"


def registered_worktree(
    repository: Repository, path: Path,
) -> Worktree | None:
    return next(
        (w for w in list_worktrees(repository.primary) if w.root == path),
        None,
    )


def reassign_command(issue: int, name: str | None = None) -> str:
    """The command that gives an issue another owner: the caller, or the
    Implementer ``name`` where the error that shows it knows the name."""
    command = f"magi-squad issue reassign --as implementer --issue {issue}"
    return command if name is None else f"{command} --to {name}"


def named_owner(repository: Repository, owner: dict) -> str:
    """The owner that a valid record gives: version 1 holds no name and
    belongs to the bare prefix. The name need not be one of the present
    configuration (#254)."""
    return owner.get(
        "implementer", repository.configuration.implementer.agent_name)


def recorded_owner(
    repository: Repository, record: Path,
) -> tuple[bool, str]:
    """Whether a started issue has a record, and its owner. Like version 1,
    a missing record holds no name; one that is not valid is an error (exit
    3)."""
    present = entry_remains(record)
    return present, named_owner(
        repository,
        read_implementation(repository, record) if present else {},
    )


def pr_owner(repository: Repository, pr: int) -> str:
    """The owner of a pull request. One that no record names, or several,
    has none (exit 1), not even the bare prefix; a record that is not valid
    is an error (exit 3)."""
    found = [record for _, _, record in named_implementations(repository, pr)]
    if len(found) == 1:
        # The record can have changed or gone since it was found, and then it
        # names this PR no more (REV-2 of PR #269).
        try:
            owner = read_implementation(repository, found[0])
        except RetainedError:
            if entry_remains(found[0]):
                raise
        else:
            if owner["pr"] == pr:
                return named_owner(repository, owner)
        found = []
    raise MagiSquadError(
        f"PR #{pr} has no owner: " + (
            "several ownership records name it: "
            + ", ".join(map(str, found)) if found
            else "no ownership record of a worktree under the worktree"
            " root names it"
        ) + "; the Developer inspects the worktrees"
    )


def reported_pr_owner(repository: Repository, pr: int) -> str | None:
    """The owner as ``status`` reports it: null in place of an error."""
    try:
        return pr_owner(repository, pr)
    except (MagiSquadError, OSError):
        return None


def reported_issue(
    repository: Repository, issue: int, comments: Iterable[Evidence],
) -> dict:
    """The owner and the ``START`` that counts, as ``issue view`` reports
    them, both from one read of the record: null in place of an error, and
    null for an issue that has not started.

    The record names the comment (§5.2), so an old ``START`` does not count
    again after the issue was moved, or given up and started again (#249).
    """
    path = issue_worktree(repository, issue)
    nothing = {"implementer": None, "start": None}
    try:
        if registered_worktree(repository, path) is None:
            return nothing
        record = linked_record(repository, path)
        owner = (read_implementation(repository, record)
                 if entry_remains(record) else {})
    except (MagiSquadError, OSError):
        return nothing
    name = named_owner(repository, owner)
    account = repository.configuration.implementer.forge_account
    for comment in comments:
        if comment.id != owner.get("start_comment"):
            continue
        said = read_start(comment, account)
        if said is not None and said["implementer"] == name:
            return {"implementer": name, "start": {
                "id": comment.id, "author": comment.author,
                "created_at": comment.created_at, **said,
                "branch": owner["branch"], "worktree": owner["path"],
                "pr": owner["pr"],
            }}
    return {"implementer": name, "start": None}


def owned_issues(repository: Repository) -> list[OwnedIssue]:
    """Every issue that is started and not finished: those with a valid
    record. A valid record is in the Git directory of the worktree
    ``<worktree_root>/issue-<N>``, and Git registers a worktree for as long
    as it has that directory."""
    found: list[OwnedIssue] = []
    for record in implementation_records(repository):
        try:
            owner = read_implementation(repository, record)
        except RetainedError:
            continue
        found.append({
            "issue": owner["issue"], "pr": owner["pr"],
            "worktree": owner["path"],
            "implementer": named_owner(repository, owner),
        })
    return sorted(found, key=lambda entry: entry["issue"])


def unfinished_issues(
    repository: Repository, name: str,
) -> list[UnfinishedIssue]:
    """The issues that an Implementer has started and not finished."""
    return issues_of(owned_issues(repository), name)


def issues_of(owned: list[OwnedIssue], name: str) -> list[UnfinishedIssue]:
    """The issues of ``owned`` that one Implementer owns."""
    return [
        {key: entry[key] for key in ("issue", "pr", "worktree")}
        for entry in owned if entry["implementer"] == name
    ]


def left_unfinished(
    owned: list[OwnedIssue], client: HerdrClient,
) -> list[OwnedIssue] | None:
    """The issues of ``owned`` whose owner is gone; null when a session or
    the directory of an agent with an owner's name could not be read."""
    survey = client.survey()
    owners = {entry["implementer"] for entry in owned}
    named = [
        agent for found in survey for agent in found.agents
        if agent.name in owners
    ]
    if any(found.unread is not None for found in survey) or any(
        agent.here is None for agent in named
    ):
        return None
    present = {agent.name for agent in named if agent.here}
    return [entry for entry in owned if entry["implementer"] not in present]


def running_caller(
    repository: Repository, client: HerdrClient,
) -> tuple[HerdrSession, HerdrAgent]:
    """The calling Implementer: the agent in the caller's pane, when it is
    an Implementer that runs (§8.2, #254)."""
    session, agent = client.caller()
    implementer = repository.configuration.implementer
    if runs(agent, implementer):
        return session, agent
    where = f"the agent in pane {agent.pane} of session {session.name}"
    if agent.name is None:
        reason = f"{where} has no name"
    else:
        reason = f"{where}, {agent.name!r}, is not an Implementer that runs: "
        if agent.name not in implementer.names:
            reason += (
                f"its name is neither {implementer.agent_name!r} nor one of"
                f" {implementer.pool[0]} to {implementer.pool[-1]}"
            )
        else:
            reason += str(not_running(agent, repository))
    raise MagiSquadError(
        f"{reason}; the Developer starts an Implementer with magi-squad"
        " implementer launch"
    )


def own_name(repository: Repository) -> dict:
    """``implementer name``: the caller's name, its own unfinished issues,
    and those that others left."""
    client = HerdrClient(repository.primary, repository=repository)
    # Read before the agents are listed: an Implementer that is launched and
    # takes an issue over in between is no owner that has gone.
    owned = owned_issues(repository)
    session, agent = running_caller(repository, client)
    return {
        "implementer": agent.name,
        "session": session.name,
        "pane": agent.pane,
        "own_unfinished": issues_of(owned, agent.name),
        "left_unfinished": left_unfinished(owned, client),
    }


def chosen_name(
    repository: Repository, to: str | None, client: HerdrClient,
) -> str:
    """The Implementer that a command acts for: ``--to``, for which nothing
    is checked and Herdr is not called, or else the caller."""
    if to is None:
        try:
            return running_caller(repository, client)[1].name
        except CallerUnknownError as error:
            raise MagiSquadError(
                f"{error}; --to takes the name that the Developer gives"
            ) from None
    implementer = repository.configuration.implementer
    if to not in implementer.names:
        raise MagiSquadError(
            f"--to {to!r} is no Implementer name: it must be"
            f" {implementer.agent_name!r} or one of"
            f" {', '.join(implementer.pool)}"
        )
    return to


def local_branch(repository: Repository, branch: str) -> bool:
    ref = f"refs/heads/{branch}"
    result = run_git(
        repository.primary, "show-ref", "--verify", "--quiet", ref
    )
    if result.returncode not in (0, 1):
        raise MagiSquadError(result.stderr.strip())
    return result.returncode == 0


def refuse_branch(repository: Repository, branch: str) -> None:
    """Refuse a name that is not valid, the base branch, or one in use."""
    # Git also expands forms such as @{-1}; only a plain name comes back
    # unchanged.
    checked = run_git(
        repository.primary, "check-ref-format", "--branch", branch
    )
    if checked.returncode or checked.stdout.rstrip("\n") != branch:
        raise MagiSquadError(f"--branch is not a valid branch name: {branch}")
    if branch == repository.configuration.base_branch:
        raise MagiSquadError(f"--branch is the base branch: {branch}")
    if local_branch(repository, branch):
        raise MagiSquadError(f"the branch {branch} exists already")
    ref = f"refs/heads/{branch}"
    remote = git_output(
        repository.primary, "ls-remote", "--heads", "origin", ref
    )
    # A branch name can hold characters at which split() would divide it.
    if any(line.split("\t")[1:] == [ref] for line in remote.split("\n")):
        raise MagiSquadError(f"the branch {branch} exists already on origin")


def refuse_started(repository: Repository, issue: int, path: Path) -> None:
    """Refuse an issue whose worktree path is taken."""
    if registered_worktree(repository, path) is None:
        if entry_remains(path):
            raise MagiSquadError(
                f"{path} exists already and is not a registered worktree"
            )
        return
    message = f"issue #{issue} has started: its worktree is {path}"
    try:
        recorded = entry_remains(linked_record(repository, path))
    except (MagiSquadError, OSError) as error:
        raise MagiSquadError(f"{message}; {error}") from None
    if not recorded:
        message += (
            "; it has no ownership record; on the Developer's instruction,"
            f" run {reassign_command(issue)}"
        )
    raise MagiSquadError(message)


@dataclass(frozen=True)
class Assignment:
    """What an agent passes on when it starts an issue for another
    Implementer (§8.11, #249)."""

    # ``approved`` or ``developer``, as the START line gives it.
    merge: str
    # The Developer's words, as start_text() gives them.
    text: str
    # The command that is running, for the errors that ask to repeat it.
    command: str

    def start(self, name: str) -> dict:
        """What ``read_start`` reads from the comment of this assignment."""
        return {"implementer": name, "merge": self.merge, "text": self.text}


@dataclass(frozen=True)
class StartedIssue:
    """The start that an assignment is for: a worktree that takes its place
    is another start, also for the same owner (REV-2 of PR #277)."""

    issue: int
    name: str
    path: Path
    branch: str
    identity: tuple[int, int, int]


def start_issue(
    repository: Repository, forge: Forge, issue: int, branch: str,
    to: str | None, *, accept_unfinished: bool = False,
    assignment: Assignment | None = None,
) -> dict:
    """Create the issue's worktree, branch, and ownership record.

    Nothing is created before every check has passed. The command creates
    the directory itself, because only one of two starts of the same issue
    can: ``git worktree add`` alone lets both succeed. With an
    ``assignment`` it then tells the owner, and run again it finishes a
    start whose owner was not told.
    """
    client = HerdrClient(repository.primary, repository=repository)
    name = chosen_name(repository, to, client)
    path = issue_worktree(repository, issue)
    # Before the comments: they then belong to this start or to an earlier
    # one, and a worktree that takes its place meanwhile is noticed.
    earlier = None if assignment is None else assigned_record(
        repository, issue, path, branch, name)
    record = forge.issue(issue)
    if record["number"] != issue:
        raise MagiSquadError(
            f"the forge answered with issue #{record['number']} for"
            f" issue #{issue}"
        )
    if record["is_pull_request"]:
        raise MagiSquadError(f"#{issue} is a pull request, not an issue")
    if record["state"] != "open":
        raise MagiSquadError(f"issue #{issue} is not open")
    if earlier is not None:
        return {
            "issue": issue,
            "implementer": name,
            "branch": branch,
            "worktree": str(path),
            # Null: this run created nothing and asked for no blockers.
            "base": None,
            "accepted_unfinished": other_unfinished(repository, name, issue),
            "blockers_shown": None,
            "assignment": finish_start(
                repository, forge, record["comments"], *earlier, assignment,
                client),
        }
    # Before the branch: a repeated start names the worktree, not its branch.
    refuse_started(repository, issue, path)
    refuse_branch(repository, branch)
    blockers = forge.issue_dependencies(issue)["blocked_by"]
    waiting = [
        f"{b['repository']}#{b['number']}" for b in blockers or ()
        if b["state"] == "open"
    ]
    if waiting:
        raise GateError(
            f"issue #{issue} is blocked by open issues: {', '.join(waiting)}"
        )
    unfinished = unfinished_issues(repository, name)
    if unfinished and not accept_unfinished:
        raise GateError(
            f"Implementer {name!r} owns unfinished issues: " + "; ".join(
                f"#{entry['issue']} ("
                + (f"PR #{entry['pr']}" if entry["pr"] else "no PR")
                + f", {entry['worktree']})" for entry in unfinished
            ) + "; --accept-unfinished starts another one, only on the"
            " Developer's explicit instruction"
        )
    if assignment is not None:
        client.require_ready(name)
    base_branch = repository.configuration.base_branch
    tracking = f"refs/remotes/origin/{base_branch}"
    git_output(
        repository.primary, "fetch", "origin",
        f"+refs/heads/{base_branch}:{tracking}",
    )
    base = git_output(
        repository.primary, "rev-parse", "--verify", f"{tracking}^{{commit}}"
    )
    add_worktree(repository, issue, path, branch, base, name)
    try:
        written = linked_record(repository, path)
        started = StartedIssue(
            issue, name, path, branch, checkout_identity(written))
        with ownership_lock(written):
            if entry_remains(written):
                raise MagiSquadError("another command has written one")
            owner = new_implementation(repository, path, branch, issue, name)
            if assignment is not None:
                owner["start_comment"] = None
            write_implementation(written, owner)
    except (MagiSquadError, OSError, ValueError) as error:
        raise RetainedError(
            f"issue #{issue} has started in {path}, but its ownership record"
            f" could not be written: {error}; run"
            f" {reassign_command(issue, name)} to write it"
        ) from None
    result = {
        "issue": issue,
        "implementer": name,
        "branch": branch,
        "worktree": str(path),
        "base": base,
        "accepted_unfinished": unfinished,
        # False: the forge did not show which issues block this one.
        "blockers_shown": blockers is not None,
    }
    if assignment is not None:
        result["assignment"] = hand_over(
            repository, forge, started, assignment, client)
    return result


def other_unfinished(
    repository: Repository, name: str, issue: int,
) -> list[UnfinishedIssue]:
    """The unfinished issues of an Implementer without ``issue``."""
    return [entry for entry in unfinished_issues(repository, name)
            if entry["issue"] != issue]


def assigned_record(
    repository: Repository, issue: int, path: Path, branch: str, name: str,
) -> tuple[StartedIssue, int | None] | None:
    """What an earlier run of the same assignment left, with the ID of the
    ``START`` that its record holds, or null.

    ``issue start`` without an assignment writes no ``start_comment``, and
    ``issue reassign`` removes it, so neither can be finished as one. Once
    the issue has a pull request, its owner has begun.
    """
    if registered_worktree(repository, path) is None:
        return None
    try:
        record = linked_record(repository, path)
        # Before the record: a worktree that takes this one's place in
        # between then differs from what was read.
        identity = checkout_identity(record)
        owner = read_implementation(repository, record)
    except (MagiSquadError, OSError):
        return None
    same = (owner.get("implementer"), owner["branch"], owner["pr"]) == (
        name, branch, None)
    if not same or "start_comment" not in owner:
        return None
    return (StartedIssue(issue, name, path, branch, identity),
            owner["start_comment"])


def finish_start(
    repository: Repository, forge: Forge, comments: tuple[Evidence, ...],
    started: StartedIssue, noted: int | None, assignment: Assignment,
    client: HerdrClient,
) -> dict:
    """Run the same assignment again: post and note only what is missing,
    and send the line, but never ``/clear``, because the Implementer may
    have begun already.

    The ``START`` that the record names must say the same. When it names
    none, an earlier run may have posted one without learning the forge's
    answer, and nothing local holds what it said: the newest one for this
    Implementer decides then, so another ``--merge`` never takes the place
    of a kept merge (REV-1 of PR #277).
    """
    issue, name = started.issue, started.name
    account = repository.configuration.implementer.forge_account
    said = {comment.id: read_start(comment, account) for comment in comments}
    found, hint = noted, ""
    if noted is None:
        newest = max(
            (comment for comment in comments
             if (start := said[comment.id]) is not None
             and start["implementer"] == name),
            key=order, default=None)
        if newest is not None:
            found = newest.id
            hint = (
                "; when that comment belongs to an earlier start of the"
                f" issue, the Developer tells {name!r} in its own pane to go"
                " on with the issue"
            )
    if found is not None and said.get(found) != assignment.start(name):
        raise MagiSquadError(
            f"issue #{issue} has started for {name!r} already, and its START"
            f" comment {found} does not hold the same words and the same"
            f" --merge; nothing was changed{hint}"
        )
    try:
        client.require_ready(name)
    except MagiSquadError as error:
        message = f"issue #{issue} has started for {name!r} already; {error}"
        raise (GateError(message) if isinstance(error, GateError)
               else MagiSquadError(message)) from None
    return hand_over(
        repository, forge, started, assignment, client,
        comment=found, again=True,
    )


class StartReplacedError(RetainedError):
    """The issue was given to another owner, or given up and started again,
    while its START was posted, so the same command cannot finish it."""


def note_start(
    repository: Repository, started: StartedIssue, comment: int,
) -> None:
    """Write into the ownership record which ``START`` counts (§5.2)."""
    issue = started.issue
    record = linked_record(repository, started.path)
    with ownership_lock(record):
        # Before the record, which another worktree may not have yet.
        same = checkout_identity(record) == started.identity
        owner = read_implementation(repository, record) if same else None
        if owner is None or owner["branch"] != started.branch:
            raise StartReplacedError(
                f"issue #{issue} was given up and started again meanwhile;"
                f" the posted START comment {comment} does not count, and the"
                " new start was left as it is: only issue reassign changes"
                " its owner"
            )
        if owner.get("implementer") != started.name or (
            "start_comment" not in owner
        ):
            # A reassignment to the same name drops the field too, but only
            # after one to another name.
            raise StartReplacedError(
                f"issue #{issue} has started, but it has another owner now:"
                " issue reassign changed the owner meanwhile, and it is"
                f" {named_owner(repository, owner)!r}; the posted START"
                f" comment {comment} does not count"
            )
        if owner["start_comment"] is None:
            write_implementation(record, {**owner, "start_comment": comment})
        elif owner["start_comment"] != comment:
            raise MagiSquadError(
                "another run has recorded the START comment"
                f" {owner['start_comment']} meanwhile"
            )


def post_start(
    repository: Repository, forge: Forge, started: StartedIssue,
    assignment: Assignment,
) -> int:
    """Post the ``START``. The forge's answer must hold what was sent, as
    ``issue view`` will read it, before its ID may count."""
    line = render_line(
        "start", implementer=started.name, merge=assignment.merge)
    comment = forge.comment(started.issue, f"{line}\n\n{assignment.text}")
    account = repository.configuration.implementer.forge_account
    if read_start(comment, account) != assignment.start(started.name):
        raise MagiSquadError(
            f"the forge answered with a comment {comment.id} that is not the"
            " START that was sent"
        )
    return comment.id


def hand_over(
    repository: Repository, forge: Forge, started: StartedIssue,
    assignment: Assignment, client: HerdrClient, *,
    comment: int | None = None, again: bool = False,
) -> dict:
    """Post the ``START``, name it in the record, and tell the Implementer
    (§8.11, #249). ``comment`` is a ``START`` that is there already.

    The issue has started when this begins, so a step that fails leaves the
    worktree, and the same command finishes the start.
    """
    issue, name = started.issue, started.name
    posted = comment is None
    cleared = False
    step = "posting the START comment"
    try:
        if comment is None:
            comment = post_start(repository, forge, started, assignment)
        step = f"recording the START comment {comment}"
        note_start(repository, started, comment)
        step = "the second look at the Implementer"
        client.require_ready(name, again=True)
        # An Implementer that works on another issue keeps its conversation.
        if not again and not other_unfinished(repository, name, issue):
            step = f"sending {FRESH_SESSION}"
            client.prompt(name, FRESH_SESSION)
            cleared = True
        step = "sending the start line"
        client.prompt(name, start_line(
            repository.configuration.implementer.kind, issue))
    except StartReplacedError:
        raise
    except (MagiSquadError, OSError, ValueError) as error:
        raise RetainedError(
            f"issue #{issue} has started for {name!r} in {started.path}, but"
            f" the start is not finished: {step} failed: {error}; the same"
            f" command run again finishes it: {assignment.command}"
        ) from None
    return {
        "merge": assignment.merge,
        "comment": comment,
        "posted": posted,
        "cleared": cleared,
    }


def add_worktree(
    repository: Repository, issue: int, path: Path, branch: str, base: str,
    name: str,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.mkdir()
    except FileExistsError:
        raise MagiSquadError(
            f"{path} exists already; another start may have created it"
        ) from None
    try:
        git_output(
            repository.primary, "worktree", "add", "--no-track", "-b",
            branch, str(path), base,
        )
    except MagiSquadError as error:
        # Git may have registered the worktree before it failed, for
        # example when a post-checkout hook fails.
        if registered_worktree(repository, path) is not None:
            raise RetainedError(
                f"git worktree add failed: {error}; the worktree {path} is"
                " registered without an ownership record; inspect it, and"
                f" run {reassign_command(issue, name)} to keep it"
            ) from None
        left = ""
        try:
            path.rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            left += f"; {path} is not empty and stays"
        if local_branch(repository, branch):
            left += (
                f"; the branch {branch} stays, so a new start needs another"
                " branch name"
            )
        raise MagiSquadError(
            f"git worktree add failed: {error}{left}"
        ) from None


def refuse_present_owner(owner: str, issue: int, client: HerdrClient) -> None:
    """Refuse a takeover unless the owner is gone (spec §5.2, #254).

    An agent that shows that it is not gone decides before anything that
    could not be read.
    """
    survey = client.survey()
    named = [
        (found.session.name, agent) for found in survey
        for agent in found.agents if agent.name == owner
    ]
    for session, agent in named:
        if agent.here:
            raise GateError(
                f"issue #{issue} belongs to {owner!r}, which is not gone: its"
                f" agent in the Herdr session {session} is {agent.state}"
            )
    unread = [
        f"session {found.session.name} ({found.unread})" for found in survey
        if found.unread is not None
    ] + [
        f"the working directory of its agent in session {session}"
        for session, agent in named if agent.here is None
    ]
    if unread:
        raise MagiSquadError(
            f"cannot tell whether {owner!r}, the owner of issue #{issue}, is"
            f" gone; could not be read: {', '.join(unread)}"
        )


def reassign_issue(
    repository: Repository, issue: int, to: str | None,
) -> dict:
    """Record another owner for a started issue; no forge call.

    With ``to`` nothing asks whether the owner still runs. Without it the
    caller takes the issue over, which needs an owner that is gone.
    """
    client = HerdrClient(repository.primary, repository=repository)
    path = issue_worktree(repository, issue)
    checked = failure = None
    if to is None:
        # The owner as it was before the agents are listed. One that takes
        # the issue over later can be missing in that listing, and the read
        # under the lock finds it (REV-1 of PR #269).
        try:
            checked = recorded_owner(
                repository, linked_record(repository, path))
        except (MagiSquadError, OSError) as error:
            failure = error
    name = chosen_name(repository, to, client)
    worktree = registered_worktree(repository, path)
    if worktree is None:
        raise MagiSquadError(f"no worktree is registered at {path}")
    if worktree.branch is None:
        raise MagiSquadError(f"no branch is checked out in {path}")
    record = linked_record(repository, path)

    if failure is not None:
        raise failure
    if checked is not None and checked[1] != name:
        refuse_present_owner(checked[1], issue, client)
    previous = None
    with ownership_lock(record):
        if checked is not None:
            # Another command can have written the record since the check.
            now = recorded_owner(repository, record)
            if now != checked:
                raise GateError(
                    f"the ownership record of issue #{issue} changed while"
                    f" this command checked its owner {checked[1]!r}: the"
                    f" owner is {now[1]!r} now; nothing was changed"
                )
        if entry_remains(record):
            owner = read_implementation(repository, record)
            previous = owner.get("implementer")
            changed = previous != name
            owner = {**owner, "schema_version": 2, "implementer": name}
            if changed:
                # A START counts only for the Implementer it was written
                # for, also when the issue comes back to it (#249).
                owner.pop("start_comment", None)
        else:
            owner = new_implementation(
                repository, path, worktree.branch.removeprefix("refs/heads/"),
                issue, name,
            )
            changed = True
        if changed:
            write_implementation(record, owner)
    return {
        "issue": issue,
        "implementer": name,
        # Null: there was no record, or one of version 1.
        "previous": previous,
        "changed": changed,
        "pr": owner["pr"],
        "worktree": str(path),
        "other_unfinished": other_unfinished(repository, name, issue),
    }
