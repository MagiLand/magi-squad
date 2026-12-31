"""``inbox``: what each unfinished issue waits for, and which Implementer is
free (spec §10.2, #249).

Nothing stores an inbox. The command derives it from the ownership records,
from each pull request as ``status`` reads it, and from Herdr.
"""

from __future__ import annotations

import time

from .commands import state_for
from .forge import Forge
from .herdr import (
    HerdrAgent,
    HerdrClient,
    HerdrError,
    SessionAgents,
    format_herdr_error,
    not_running,
    reviewer_name,
)
from .initialization import MagiSquadError, Repository
from .owners import OwnedIssue, owned_issues

# Who acts next, for each next action of ``status`` (§7.9).
WAITS_FOR = {
    "merged": "implementer",
    "closed": "developer",
    "address_findings": "implementer",
    "merge": "implementer",
    "approved": "developer",
    "stopped": "developer",
    "needs_decision": "developer",
    "checkpoint": "implementer",
    "open_threads": "implementer",
    "push": "implementer",
    "reviewer_live": "reviewer",
    "launch_review": "implementer",
}
# The state that is shown when several sessions hold an agent of one name:
# the first one that any of them has.
STATES = ("blocked", "working", "unknown", "starting", "idle", "done")
# How often ``--wait-free`` looks again, and the longest wait that it keeps
# apart from a longer one: a clock cannot add every whole number.
WAIT_FREE_INTERVAL_SECONDS = 2.0
LONGEST_WAIT_SECONDS = 10 ** 9


class ReviewerReads(HerdrClient):
    """Keeps each Reviewer as ``status`` read it, so that whether it is
    there and whether it is blocked come from one read (REV-3 of PR #277)."""

    def __init__(
        self, repository: Repository, deadline: float | None = None,
    ) -> None:
        super().__init__(repository.primary, repository=repository)
        self.deadline = deadline
        self.reviewers: dict[str, dict[str, object] | None] = {}

    def _call_timeout(self) -> float:
        """No call starts after the deadline, and none runs past it, so
        Git and several slow sessions share the time that is left (#243)."""
        usual = super()._call_timeout()
        if self.deadline is None:
            return usual
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise HerdrError("the time to wait is over")
        return min(left, usual)

    def get_agent(self, name: str) -> dict[str, object] | None:
        self.reviewers[name] = super().get_agent(name)
        return self.reviewers[name]


class Sessions:
    """The agents of the running Herdr sessions, from one listing of each."""

    def __init__(
        self, repository: Repository, deadline: float | None = None,
    ) -> None:
        self.repository = repository
        self.client = ReviewerReads(repository, deadline)
        self.found: tuple[SessionAgents, ...] = ()
        try:
            self.found = self.client.survey()
            self.unread = [
                {"session": found.session.name, "reason": found.unread}
                for found in self.found if found.unread is not None
            ]
        except MagiSquadError as error:
            # No session is known, so none can be named.
            self.unread = [{"session": None,
                            "reason": format_herdr_error(str(error))}]
            self.implementers = None
            return
        try:
            session = self.client.session()
            # The one session in which ``status`` looks for a Reviewer.
            self.implementers = next(
                found for found in self.found if found.session == session)
        except MagiSquadError:
            self.implementers = None

    def named(self, name: str) -> list[HerdrAgent]:
        """The agents of a name, without those of another repository. One
        whose directory could not be read may be one of this repository."""
        return [agent for found in self.found for agent in found.agents
                if agent.name == name and agent.here is not False]

    def names(self) -> set[str]:
        """The Implementer names of the agents that work here."""
        known = self.repository.configuration.implementer.names
        return {agent.name for found in self.found for agent in found.agents
                if agent.here and agent.name in known}

    def state(self, name: str) -> str | None:
        states = [agent.state for agent in self.named(name) if agent.here]
        return min(states, key=STATES.index, default=None)

    def ready(self, name: str) -> bool:
        """Whether the Implementer runs and is ready for input, in every
        session that holds an agent of its name."""
        agents = self.named(name)
        return bool(agents) and all(
            agent.ready and not_running(agent, self.repository) is None
            for agent in agents)

    def busy(self, name: str) -> bool:
        """Whether the Implementer works or starts, so that it can soon be
        ready for input. Not when any agent of its name cannot be: one of
        another kind, or one whose directory could not be read."""
        kind = self.repository.configuration.implementer.kind.value
        return self.state(name) in ("working", "starting") and all(
            agent.here and agent.kind in (None, kind)
            for agent in self.named(name))

    def owner_must_wait(self, name: str) -> bool:
        """Whether an Implementer cannot go on without the Developer: its
        agent is blocked, or no running session has it. An agent of another
        kind is not that agent, and one that is starting is (§8.2)."""
        kind = self.repository.configuration.implementer.kind.value
        agents = [agent for agent in self.named(name)
                  if agent.kind in (None, kind)]
        if any(agent.state == "blocked" for agent in agents if agent.here):
            return True
        return not agents and not self.unread

    def reviewer_blocked(self, pr: int, head: str) -> bool:
        """Whether the Reviewer that ``status`` has found is blocked."""
        agent = self.client.reviewers.get(reviewer_name(pr, head))
        return agent is not None and agent.get("agent_status") == "blocked"


def wait_free(repository: Repository, seconds: int) -> None:
    """Wait until no Implementer without an unfinished issue is at work, and
    at most that long (#243). An Implementer whose pull request was merged
    still writes its report, and only then can it take an issue.

    This reads Herdr, Git's list of the worktrees, and the ownership
    records, never the forge. A list that cannot be read ends the wait; the
    reading that follows then says what is wrong.
    """
    deadline = time.monotonic() + min(seconds, LONGEST_WAIT_SECONDS)
    while time.monotonic() < deadline:
        sessions = Sessions(repository, deadline)
        owners = {entry["implementer"] for entry in owned_issues(repository)}
        if not any(map(sessions.busy, sessions.names() - owners)):
            return
        time.sleep(max(0, min(
            WAIT_FREE_INTERVAL_SECONDS, deadline - time.monotonic())))


def inbox(
    repository: Repository, forge: Forge, only: str | None,
    wait: int | None = None,
) -> dict:
    """What every Implementer has to do, or only the one of a name, after
    ``wait_free`` when ``wait`` gives a time."""
    owned = owned_issues(repository)
    if only is not None:
        if only not in repository.configuration.implementer.names and all(
            entry["implementer"] != only for entry in owned
        ):
            raise MagiSquadError(
                f"--implementer {only!r} is no Implementer name and owns no"
                " unfinished issue"
            )
    if wait is not None:
        # The records can change meanwhile, so that all of it is read anew.
        wait_free(repository, wait)
        return inbox(repository, forge, only)
    if only is not None:
        owned = [entry for entry in owned if entry["implementer"] == only]
    sessions = Sessions(repository)
    names = sessions.names() | {entry["implementer"] for entry in owned}
    found = []
    for name in sorted(names if only is None else names & {only}):
        issues = [
            waiting(repository, forge, sessions, entry)
            for entry in owned if entry["implementer"] == name
        ]
        found.append({
            "implementer": name,
            "state": sessions.state(name),
            "free": sessions.ready(name) and not issues,
            "issues": issues,
        })
    return {"implementers": found, "unread_sessions": sessions.unread}


def waiting(
    repository: Repository, forge: Forge, sessions: Sessions,
    entry: OwnedIssue,
) -> dict:
    """One unfinished issue, and who acts next on it."""
    owner, pr = entry["implementer"], entry["pr"]
    action = error = None
    waits_for: str | None = "implementer"
    reviewer_blocked = False
    if pr is not None:
        try:
            state = state_for(
                repository, forge.snapshot(pr),
                herdr_client=sessions.client, include_reviewer=True,
            )
            action = state["next_action"]
            waits_for = WAITS_FOR[action]
            reviewer_blocked = action == "reviewer_live" and (
                sessions.reviewer_blocked(pr, state["target"]["head"]))
        except (MagiSquadError, OSError, ValueError) as failure:
            waits_for, error = None, str(failure)
    if reviewer_blocked or (
        waits_for == "implementer" and sessions.owner_must_wait(owner)
    ):
        waits_for = "developer"
    elif action == "launch_review" and sessions.implementers is None:
        # ``status`` could not look for a Reviewer, and one may be at work.
        waits_for = None
    return {
        "issue": entry["issue"],
        "pr": pr,
        "worktree": entry["worktree"],
        "next_action": action,
        "waits_for": waits_for,
        "check_pane": waits_for == "implementer" and sessions.ready(owner),
        "error": error,
    }
