# Magi Squad

Magi Squad carries an issue from implementation through review to merge with
two agents, an Implementer and a Reviewer, under the Developer's authority. An
optional third one, the Coordinator, assigns issues to the Implementers.

## Language

**Loop state**:
The Task, pull request, review, decision, stop, budget, and CI state that Agent
Squad derives for the review loop. It is the only source of authority over what
the loop does next.
_Avoid_: forge state, PR state (for the whole of it)

**Forge evidence**:
Anything an agent reads from the forge beyond loop state, such as a job's log
or a pull request's files. It may inform a finding, a fix, or a report, but it
never changes the Task, never stands in for loop state, and never decides what
to do next; where it disagrees with loop state, loop state governs and the
disagreement is reported.
_Avoid_: forge data, forge state

**Implementer name**:
The name under which an Implementer runs: the *bare prefix*, which the configuration sets (`implementer` by default), or the prefix, a hyphen, and one word of the pool from `alfa` to `zulu`. The launch gives out only names of the second kind, and an agent keeps its name until it exits.
_Avoid_: agent ID, configured name

**Owner**:
The Implementer that an issue and its pull request belong to, by the name in the ownership record of the issue's worktree. A started issue without a record, or with a valid record from before v1.0.0, which holds no name, belongs to the bare prefix; a damaged record gives no owner, and a pull request that no record names has none. Review requests name the owner, and only the owner receives the results and acts on them.
_Avoid_: assignee, holder

**Takeover**:
An Implementer becomes the owner of a started issue whose owner is gone, which means that no live agent with the owner's name works in this repository. The Developer asks for it with “Continue issue #N”.
_Avoid_: reassignment (which can also move an issue whose owner still runs), handoff

**Assignment**:
One agent starts an issue for an Implementer that the Developer named, or that the Coordinator chose. The Developer's words go into a comment on the issue, the `START` comment, and the assigned Implementer becomes the owner and begins the issue on one line in its pane.
_Avoid_: delegation, dispatch, reassignment (which changes the owner of a started issue)

**Coordinator**:
The optional agent that starts ready issues, from the work that the Developer named, for free Implementers. It passes on the Developer's words and has no authority of its own: it reviews, decides, and merges nothing.
_Avoid_: manager, planner, scheduler, orchestrator

**Inbox**:
What the unfinished issues of an Implementer wait for: the Implementer itself, the Reviewer, or the Developer. Magi Squad derives it each time from the ownership records, the pull requests, and Herdr, and stores nothing. It only points to an issue and is no loop state.
_Avoid_: queue, message list

**Rerun**:
A request that makes the forge run failed jobs again at the same commit, without a new push. The Implementer sends one only when the evidence shows that the change did not cause the failure.
_Avoid_: retry, re-trigger

**Early start**:
A review that may begin while the head's checks are still pending, by the repository's setting or by the Developer's recorded permission for that head. The merge still waits for the checks, for an accepted local CI run, or for the Developer's recorded permission to merge without them.
_Avoid_: parallel review, optimistic review

**Base update**:
A head that only merges the moved base branch into an approved head, or into another base update of it, without a conflict in Git's text merge. The approval counts there too, without a new review, and the merge waits for the CI checks at the new head and, where one is needed and has not passed yet, for a final run.
_Avoid_: rebase, sync, branch refresh

**Local CI run**:
A run of the repository's own check script on the Developer's machine, at the exact head of a pull request, which may stand in for checks that no runner has taken. It is not a final run.
_Avoid_: local tests, CI bypass

**Final run**:
A run of the script that the repository names for it, on the Developer's machine and on a clean copy of the approved head, after the approval and before the merge. The merge waits until it has passed, unless none is needed or the Developer allowed the merge without it.
_Avoid_: local CI run, post-approval test, smoke test

**Reach**:
The functions, loops, or steps that a limit in an acceptance criterion binds, and what may still happen outside them.
_Avoid_: scope (which is what the Task covers), coverage

**Lasting effect**:
An effect that a change has when it works as written, and that a revert does not undo, or that changes a design rule or what guards the agents. The Developer decides about it once, with the Task. A small harm is only shown.
_Avoid_: risk, possible defect, side effect

**Disposition**:
The Implementer's recorded answer to a finding: fixed by a commit, rejected as wrong or already satisfied, answered with evidence supplied afterwards, settled by a Developer decision, or sent to the Developer.
_Avoid_: response, resolution

**Closing pass**:
A review pass that verifies the fixes and reviews only the changes since the previous reviewed head, by the Developer's recorded choice at a budget stop.
_Avoid_: narrow pass, fix-only review, final pass

**Checkpoint**:
The point at which a pull request has used up its review budget, needs another review, and waits for nothing from the Developer, while an automatic extension is available.
_Avoid_: budget stop (which waits for the Developer), pause, gate

**Automatic extension**:
An enlargement of a pull request's review budget that the Implementer records without asking the Developer. The configuration limits how many a pull request gets, and none follows a budget that the Developer set.
_Avoid_: continuation, budget decision

**Deferred finding**:
A finding that a closing pass raises outside those changes and that would otherwise block. It is optional and is tracked in a follow-up issue.
_Avoid_: postponed finding, backlog finding

**Event store**:
The record, kept outside every repository, of one content-free event per run of the CLI, from which the use of the tool is measured. It is neither loop state nor forge evidence: nothing in it decides what the loop does.
_Avoid_: log, telemetry, history

**Path check**:
The comparison of the files a pull request touches with fixed groups of files and with a repository's own patterns. Its result is recorded in the event store and is not loop state: it holds nothing and no agent reads it.
_Avoid_: path rule, path hold, policy

**Base copy**:
The base's version of an instruction file, placed in the review worktree where the pull request changes that file. The Reviewer's session starts with it, and the pull request's version is what the Reviewer reviews.
_Avoid_: neutral profile, clean worktree

**Reader**:
A sub-agent that the Reviewer starts inside its own session, without that session's conversation, to read a change for one concern and report what it finds. It is part of the Reviewer and not a role: it has no forge identity, posts nothing, and decides nothing.
_Avoid_: sub-reviewer, specialist reviewer, second reviewer
