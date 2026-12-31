"""``implementer launch``: start an Implementer under a free name, in the
pane where the command is typed (spec §8.2, #254).

Herdr starts an agent only in a pane whose shell is at its prompt, so the
command cannot do it while it runs. It checks what can be checked, leaves a
helper process behind, and ends; the helper starts the agent. The helper is
this module run by itself, not a command, so it writes no event.
``coordinator launch`` does the same with its own module (#243).
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Callable

from .herdr import (
    CallerUnknownError,
    HerdrClient,
    HerdrCommandError,
    HerdrError,
    HerdrSession,
    SHELL_READY_TIMEOUT_SECONDS,
    SessionAgents,
    format_herdr_error,
    parent_processes,
    runs,
)
from .initialization import (
    AgentKind,
    MagiSquadError,
    Repository,
    load_initialized_repository,
)
from .owners import owned_issues


def launch(
    repository: Repository, kind: str | None, agent_args: tuple[str, ...],
) -> dict:
    """Check that the caller's pane can get an Implementer, and leave the
    helper that starts it. Nothing has started when this returns."""
    require_primary(repository, "implementer launch")
    implementer = repository.configuration.implementer
    if kind not in (None, implementer.kind.value):
        raise MagiSquadError(
            f"--kind {kind!r} is not implementer.kind of the configuration,"
            f" {implementer.kind.value!r}"
        )
    client = HerdrClient(repository.primary, repository=repository)
    session, pane = own_pane(client, "implementer launch")
    others = [
        found for found in client.survey() if found.session != session
    ]
    for found in others:
        for agent in found.agents:
            starting = agent.kind is None and agent.here and (
                agent.name in implementer.names)
            if starting or runs(agent, implementer):
                raise MagiSquadError(
                    f"Implementer {agent.name!r} of this repository is"
                    f" {agent.state} in another Herdr session,"
                    f" {found.session.name}; all Implementers run in one"
                    " session, so launch this one there"
                )
    if not free_names(repository, agents_of(client, session)):
        raise MagiSquadError(NO_FREE_NAME)
    leave_helper("magi_squad.implementers", session, pane, agent_args)
    return {
        "session": session.name,
        "pane": pane,
        "kind": implementer.kind.value,
        "unread_sessions": [
            found.session.name for found in others if found.unread is not None
        ],
    }


NO_FREE_NAME = (
    "no Implementer name is free: a live agent of this Herdr session has it,"
    " or an unfinished issue is owned under it"
)


def require_primary(repository: Repository, command: str) -> None:
    if repository.root != repository.primary:
        raise MagiSquadError(
            f"{command} works only in the primary checkout,"
            f" {repository.primary}, not in the linked worktree"
            f" {repository.root}"
        )


def leave_helper(
    module: str, session: HerdrSession, pane: str,
    agent_args: tuple[str, ...],
) -> None:
    """Leave the process that starts the agent once this command has ended.

    Standard error stays the pane's, for the one line after a failure.
    Standard output does not, so that nothing that reads it waits for the
    helper. -P: a file of the repository must not hide a module. It keeps
    the working directory, so that a relative PATH still finds Herdr.
    """
    subprocess.Popen(
        [
            sys.executable, "-P", "-m", module,
            session.name, session.socket_path, pane, *agent_args,
        ],
        shell=False, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
    )


def own_pane(client: HerdrClient, command: str) -> tuple[HerdrSession, str]:
    """The pane that the inherited variables name, once it is proved that
    this command runs in it. Only the two launch commands read these
    variables (§8.2)."""
    socket_path = os.environ.get("HERDR_SOCKET_PATH")
    pane = os.environ.get("HERDR_PANE_ID")
    if not socket_path or not pane:
        raise MagiSquadError(
            f"{command} runs in a Herdr pane, where HERDR_SOCKET_PATH"
            " and HERDR_PANE_ID are set"
        )
    session = next((
        found.session for found in client.survey()
        if os.path.realpath(found.session.socket_path)
        == os.path.realpath(socket_path)
    ), None)
    if session is None:
        raise MagiSquadError(
            f"HERDR_SOCKET_PATH names no running Herdr session: {socket_path}"
        )
    unproved = (
        f"cannot show that this command runs in the pane {pane} of the Herdr"
        f" session {session.name}, which HERDR_PANE_ID names"
    )
    try:
        shell = client.pane_shell(session, pane)
        parents = parent_processes()
    except CallerUnknownError as error:
        raise MagiSquadError(str(error)) from None
    except HerdrError as error:
        raise MagiSquadError(f"{unproved}: {error}") from None
    if shell not in parents:
        raise MagiSquadError(
            f"{unproved}: the pane's shell is not among the parent processes"
            " of this command"
        )
    return session, pane


def agents_of(client: HerdrClient, session: HerdrSession) -> SessionAgents:
    """The agents of one running session, or an error."""
    found = next(
        (f for f in client.survey() if f.session == session), None)
    if found is None:
        raise MagiSquadError(f"the Herdr session {session.name} has ended")
    if found.unread is not None:
        raise MagiSquadError(
            f"the agents of the Herdr session {session.name} cannot be"
            f" listed: {found.unread}"
        )
    return found


def free_names(repository: Repository, found: SessionAgents) -> list[str]:
    """The names of the pool that no live agent of the session has and no
    unfinished issue is owned under, in the pool's order (§8.2)."""
    taken = {agent.name for agent in found.agents} | {
        entry["implementer"] for entry in owned_issues(repository)
    }
    return [
        name for name in repository.configuration.implementer.pool
        if name not in taken
    ]


def start_first_free(
    repository: Repository, client: HerdrClient, session: HerdrSession,
    pane: str, agent_args: tuple[str, ...],
) -> str:
    """Start the Implementer under the first name that Herdr accepts."""
    found = agents_of(client, session)
    return start_first(
        client, session, pane, repository.configuration.implementer.kind,
        agent_args, lambda: free_names(repository, found), NO_FREE_NAME,
    )


def start_first(
    client: HerdrClient, session: HerdrSession, pane: str, kind: AgentKind,
    agent_args: tuple[str, ...], free: Callable[[], list[str]],
    none_free: str,
) -> str:
    """Start an agent under the first name of ``free`` that Herdr accepts,
    while the pane is still busy with the launch command, too."""
    names = free()
    taken: set[str] = set()
    deadline = time.monotonic() + SHELL_READY_TIMEOUT_SECONDS
    while names:
        busy = None
        try:
            client.start_agent(
                names[0], kind, pane, agent_args, session=session,
            )
            return names[0]
        except HerdrCommandError as error:
            if error.code == "agent_name_taken":
                # Another launch was faster.
                taken.add(names[0])
            elif error.code != "agent_pane_busy":
                raise
            else:
                # The launch command itself has not ended yet.
                busy = error
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        # An unfinished issue can have been given to a free name meanwhile.
        names = [name for name in free() if name not in taken]
        if busy is not None and time.monotonic() >= deadline:
            raise busy
    raise MagiSquadError(none_free)


def helper(
    arguments: list[str], role: str, start: Callable[..., object],
) -> None:
    """Start the agent, and write one line to the pane when that fails."""
    name, socket_path, pane, *agent_args = arguments
    try:
        repository = load_initialized_repository(Path.cwd())
        start(
            repository,
            HerdrClient(repository.primary, repository=repository),
            HerdrSession(name, True, socket_path), pane, tuple(agent_args),
        )
    except (MagiSquadError, OSError, ValueError) as error:
        code = getattr(error, "code", None)
        if code == "agent_not_ready":
            # The agent has its name and waits in the pane for an answer.
            return
        line = (
            f"magi-squad: the {role} did not start:"
            f" {format_herdr_error(str(error))}" + (
                "; if the program still runs in this pane, it has no name:"
                " exit it and launch again" if code == "timeout" else ""
            )
        )
        # The shell's prompt or the program's screen may be there already,
        # and a program can have switched off the terminal's line endings.
        sys.stderr.write(f"\r\n{line}\r\n")


if __name__ == "__main__":
    helper(sys.argv[1:], "Implementer", start_first_free)
