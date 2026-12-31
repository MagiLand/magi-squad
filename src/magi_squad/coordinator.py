"""The two commands for the Coordinator, the agent that assigns issues to the
Implementers (spec §4.7 and §8.12, #243).

``coordinator launch`` starts it in the pane where the command is typed, as
``implementer launch`` starts an Implementer; the helper that it leaves is
this module run by itself. ``coordinator notify`` tells it that something
has changed. Neither touches the forge.
"""

from __future__ import annotations

import sys

from .herdr import (
    HerdrClient,
    HerdrSession,
    coordinator_line,
    not_running,
)
from .implementers import (
    agents_of,
    helper,
    leave_helper,
    own_pane,
    require_primary,
    start_first,
)
from .initialization import (
    CoordinatorConfiguration,
    MagiSquadError,
    Repository,
)


def configured(repository: Repository, command: str) -> (
    CoordinatorConfiguration
):
    found = repository.configuration.coordinator
    if found is None:
        raise MagiSquadError(
            f"{command} needs the object coordinator in the configuration,"
            f" {repository.configuration_path}"
        )
    return found


def launch(repository: Repository, agent_args: tuple[str, ...]) -> dict:
    """Check that the caller's pane can get the Coordinator, and leave the
    helper that starts it. Nothing has started when this returns."""
    require_primary(repository, "coordinator launch")
    entry = configured(repository, "coordinator launch")
    try:
        return checked_launch(repository, entry, agent_args)
    except (MagiSquadError, OSError) as error:
        # The checks that both launches share do not all say which one.
        if str(error).startswith(("coordinator launch", "the Coordinator")):
            raise
        raise MagiSquadError(f"coordinator launch: {error}") from error


def checked_launch(
    repository: Repository, entry: CoordinatorConfiguration,
    agent_args: tuple[str, ...],
) -> dict:
    client = HerdrClient(repository.primary, repository=repository)
    session, pane = own_pane(client, "coordinator launch")
    unread = []
    for found in client.survey():
        for agent in found.agents:
            if agent.name == entry.agent_name and agent.here:
                raise MagiSquadError(
                    f"the Coordinator {agent.name!r} of this repository is"
                    f" {agent.state} already, in the Herdr session"
                    f" {found.session.name}; a repository has one"
                )
        if found.unread is not None:
            unread.append(
                {"session": found.session.name, "reason": found.unread})
    if agents_of(client, session).named(entry.agent_name) is not None:
        raise MagiSquadError(name_taken(entry.agent_name, session))
    leave_helper("magi_squad.coordinator", session, pane, agent_args)
    return {
        "coordinator": entry.agent_name,
        "session": session.name,
        "pane": pane,
        "kind": entry.kind.value,
        "unread_sessions": unread,
    }


def name_taken(name: str, session: HerdrSession) -> str:
    return (
        f"the Coordinator's name {name!r} is taken: a live agent of the"
        f" Herdr session {session.name} has it"
    )


def start(
    repository: Repository, client: HerdrClient, session: HerdrSession,
    pane: str, agent_args: tuple[str, ...],
) -> str:
    """What the helper does; Herdr refuses a name that is taken by then."""
    entry = configured(repository, "coordinator launch")
    return start_first(
        client, session, pane, entry.kind, agent_args,
        lambda: [entry.agent_name], name_taken(entry.agent_name, session),
    )


def notify(
    repository: Repository, issue: int, implementer: str, event: str,
) -> dict:
    """Send the Coordinator one line, in whichever session it runs.

    The Implementer's work does not depend on the line, so a Coordinator
    that cannot take it is no error; ``reason`` says why nothing was sent.
    """
    entry = configured(repository, "coordinator notify")
    if implementer not in repository.configuration.implementer.names:
        raise MagiSquadError(
            f"--implementer {implementer!r} is no name that an Implementer"
            " of this repository can have"
        )
    message = coordinator_line(entry.kind, issue, implementer, event)
    client = HerdrClient(repository.primary, repository=repository)
    session, reason = receiver(repository, client, entry)
    if session is not None:
        client.prompt(entry.agent_name, message, session=session)
    return {
        "issue": issue,
        "implementer": implementer,
        "event": event,
        "coordinator": entry.agent_name,
        "sent": session is not None,
        "reason": reason,
        "message": message,
    }


def receiver(
    repository: Repository, client: HerdrClient,
    entry: CoordinatorConfiguration,
) -> tuple[HerdrSession | None, str | None]:
    """The session whose Coordinator takes a line now, or why none does.

    One that is at work takes it too, unlike an Implementer (§8.11): its
    skill makes it look for lines that it has not acted on.
    """
    survey = client.survey()
    named = [
        (found.session, agent) for found in survey for agent in found.agents
        if agent.name == entry.agent_name and agent.here is not False
    ]
    if not named:
        unread = [
            f"{found.session.name} ({found.unread})" for found in survey
            if found.unread is not None
        ]
        return None, "no Coordinator was found" + (
            "; these Herdr sessions could not be read: " + ", ".join(unread)
            if unread else " in any running Herdr session")
    if len(named) > 1:
        return None, (
            f"{len(named)} agents have the Coordinator's name, in the Herdr"
            " sessions " + ", ".join(session.name for session, _ in named))
    session, agent = named[0]
    reason = not_running(agent, repository, entry.kind)
    if reason is None and agent.state in ("blocked", "unknown"):
        reason = ("it is blocked" if agent.state == "blocked"
                  else "Herdr does not know its state")
    if reason is not None:
        return None, (
            f"the Coordinator in the Herdr session {session.name} cannot take"
            f" a line: {reason}")
    return session, None


if __name__ == "__main__":
    helper(sys.argv[1:], "Coordinator", start)
