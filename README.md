# Magi Squad

Independent review for coding agents.

Magi Squad coordinates an Implementer and an independent Reviewer through
Herdr. The forge pull request carries the Task, reviews, findings, dispositions,
Developer decisions, and approval. Each review identifies an exact commit and
runs in a fresh detached worktree, which holds the base's copy of each
instruction file that the PR changes, such as `AGENTS.md` or a file below
`.claude/`. Starting an issue authorizes routine work through merge; higher-risk PRs wait
for the Developer's review before merging.

The long-term goal of Magi Squad is to reliably achieve a high degree of
automation in software development. "Reliably" governs the order of work: a
step is automated only once an independent check exists for what that step
produces, and the Developer keeps authority over requirements, risk, and
release.

The implementation follows the [Magi Squad specification](docs/magi-squad-spec.md)
for GitHub and Forgejo, with separate Implementer and Reviewer accounts. The
package version is `0.10.0`; the protocol tag remains `AGENT_SQUAD/0.5.0`.
Release readiness depends on the recorded checks and human-operated trials.
See [workflow verification](docs/workflow-verification.md) for deterministic
coverage and the recorded live-trial evidence.

## Install and prepare a repository

Requirements: Python 3.11 or later, Git, Herdr, Codex CLI,
Claude Code, and the installed `code-review` skill. Both agent integrations in
Herdr must be current. GitHub repositories also require GitHub CLI (`gh`).
On GitHub, authenticate `gh` as two different GitHub accounts, one for the
Implementer and one for the Reviewer; the Reviewer account needs write
permission on the consuming repository.
The Python package has no runtime dependencies outside the standard library.

Codex Reviewer delivery after startup is [verified on Herdr client and server
0.9.3 with Codex CLI 0.159.2](docs/verification/2026-09-30-issue-100.md).
Check the running server with `herdr status server`: updating the client does
not replace a running server. Resolve first-launch folder trust as a person
before expecting unattended reviews. This evidence does not establish a
minimum Herdr version, and `doctor` does not enforce a version cutoff.

Install from this checkout into your Python environment:

```bash
python -m pip install .
magi-squad --version
magi-squad skill install
```

The version is `0.10.0`. Skill installation copies the three role skills into
`~/.agents/skills` for Codex and links them from `~/.claude/skills` for Claude
Code. `--codex` selects the copies only; `--claude` selects the links only.
An existing differing file or link is refused. Inspect the difference before
using `--force` to replace it. Installation does not install `code-review`.

Start your interactive Implementer inside Herdr, in a shell pane in the
consuming repository's primary checkout. Once `magi-squad init` below has
created the configuration, type in that pane:

```bash
magi-squad implementer launch
```

The agent starts in the same pane as soon as the command has ended, with the
kind `implementer.kind` and under the first free name: `implementer-alfa`,
`implementer-bravo`, and so on to `implementer-zulu`. A name is free when no
live agent of the Herdr session has it and no unfinished issue of this
repository is owned under it. `implementer.agent_name` (default `implementer`,
at most 23 characters) sets the part before the hyphen. Native agent arguments
go after `--`, and `--kind codex` or `--kind claude` makes the command refuse
when the repository is configured for the other kind. The exit code covers the
checks before the start only: when the start itself fails, one line in the pane
says why.

The agent keeps its name until it exits, also through a new agent session
(`/new`). Restart an Implementer only with the launch command. An agent that you
start again by typing `codex` or `claude` has no name: it cannot work as an
Implementer, its issues look as if their owner had exited, and another
Implementer could take them over while it still edits their files. A name given
with `herdr agent rename` is not reliable: Claude Code lost it when the agent
began a new session.

When the launch refuses and you cannot remove the cause, start the agent by
hand. Choose a name of that list which no live agent and no unfinished issue
has. Herdr starts an agent only in a pane whose shell is at its prompt, so run
the command from another shell, with the kind (`codex` or `claude`) and the ID
of the agent's pane, which that pane's shell holds in `$HERDR_PANE_ID`:

```bash
herdr agent start implementer-alfa --kind codex --pane <pane-id>
```

This optional zsh helper starts an Implementer with the launch command, and any
other agent in the calling pane under the name that you give. It passes further
arguments to the agent after `--`; for another agent it detaches the start call,
with its output in a log file:

```zsh
hagent() {
  local name="$1"
  local kind="$2"
  shift 2
  if [[ "$name" == implementer ]]; then
    magi-squad implementer launch --kind "$kind" -- "$@"
    return
  fi
  herdr agent start "$name" \
    --kind "$kind" \
    --pane "$HERDR_PANE_ID" \
    -- "$@" \
    >/tmp/herdr-agent-start-"$name".log 2>&1 &!
}
```

Running `hagent implementer codex` in a pane launches an Implementer there.

Several Implementers can work in one repository at the same time, each on its
own issues, branches, and pull requests. Launch each one in its own pane of the
same Herdr session. All of them have the same kind and share the one
Implementer account. Begin a new agent session (`/new`) in the pane for each
issue, unless another Implementer starts the issue there for you: that start
begins the fresh session itself
([Let one Implementer start an issue for another](#let-one-implementer-start-an-issue-for-another)).
Do not leave text that you typed and did not send in the pane of an Implementer:
it is joined with the next line that is sent there, and a start can be lost that
way. After an upgrade of Magi Squad, launch each Implementer again before the
first such start, because a running one can still have the old skill in its
conversation. The Implementer whose name is recorded for an issue is its owner:
requests for a review name the owner, and results go to it. A started issue
whose worktree has no ownership record, or has one that a version before v1.0.0
wrote, belongs to the *bare prefix*, which is `implementer.agent_name` without a
word. An agent with that name still counts as an Implementer, but the launch
never gives the name out. A damaged record gives no owner: the command that needs
it names the file and stops.

Each Implementer finds out its own name with `magi-squad implementer name`. When
the command cannot show which pane is the agent's own, for example because the
agent's sandbox hides the process list, the Implementer asks you for its name.

Herdr can run several named sessions. Magi Squad finds the one running
session in which at least one Implementer runs: an agent with such a name and
the configured kind that works inside this repository. The commands that start,
close, or notify an agent of a review send every Herdr call there, whatever
session the calling process inherited, and refuse when no session or more than
one matches. So keep all Implementers of a repository in one session. The launch
starts its agent in the session of its own pane, and refuses when an Implementer
runs in another one. `implementer name`, and `issue start` and `issue reassign`
without `--to`, read every running session to find the Implementer that calls
them. `inbox` reads every running session too, and also works when Implementers
run in none or in more than one.
`doctor` names the session it found, and its “Herdr Implementer session” row
warns when no Implementer runs. It has one “Implementer identity” row for each
Implementer that runs. Such a row warns about an agent that is still starting,
and fails for one that has another kind. When it finds none of these, one row
warns that no Implementer runs, or fails when a Herdr session could not be read.

A Coordinator may run in another session than the Implementers
([Let a Coordinator assign the issues](#let-a-coordinator-assign-the-issues)).
When the configuration has one, the `doctor` row “Coordinator” says whether it
runs; that it does not run is a warning.

There is one exception to the rule that these commands use one session. Before
`reviewer close`, `reviewer launch`, `pr merge`, or `pr cleanup` removes a
Reviewer's checkout, and before a launch starts a Reviewer in it again, the
command looks in the session of the Implementers for the workspace that the
checkout's ownership record names. When the workspace is not there, it also
reads the other running sessions, and changes nothing in them. While one of them
may still use the checkout, or cannot be read, the checkout stays, and the
message names that session. Wait for the Reviewer's result, close its workspace
there, or stop that session; then run the command again. After `pr merge`, which
has merged the PR by then, that command is `pr cleanup`. A launch for a new head
needs no second run: it goes on and lists the Reviewer that it left, and a later
launch and the merge try again to close that Reviewer. When the record names no
workspace, the check of the other sessions is left out.

The check protects only a Reviewer in another session. In the session of the
Implementers, `reviewer close`, `pr merge`, `pr cleanup`, and a launch for a new
head close a Reviewer also while it works, and delete its checkout.
`review-worktree remove` has no such check: it asks no Herdr session, so it
deletes the checkout also while a Reviewer works in it, in any session. Files in
a deleted checkout that are not committed cannot be recovered. For the checkout
of a Reviewer, use `reviewer close`, once its result is there, it has stopped
without one, or you no longer want the review. Use `review-worktree remove` only
for a checkout that nobody uses any more.

Then initialize, substituting the two account names:

```bash
magi-squad init --implementer-account <login> --reviewer-account <different-login>
magi-squad doctor
magi-squad doctor --live-reviewer
```

`init` derives the repository and default branch from `origin`, creates
schema 2 configuration at `.agent-squad/config.json`, and adds `.agent-squad/`
and `.agent-squad-review/` to Git's local exclusions. It leaves the committed
`.gitignore` alone. Existing configuration is validated and kept. Schema 1 is
refused: move that configuration aside and rerun `init`; no migration is offered.
Configuration written by v0.6.x for two accounts loads unchanged. One written
for a shared account is refused: move it aside and rerun `init` with two
accounts.

The defaults are Codex implementing, Claude Code reviewing, three review
passes, which the Implementer may extend once by three more without asking you,
and a merge commit. To reverse the agents, edit the existing
`implementer.kind` and `reviewer.kind` configuration fields before the trial.
See [configuration](docs/magi-squad-spec.md#9-configuration-schema-version-2)
for account, branch, merge method, and directory settings.

`doctor` checks both forge identities, Reviewer permission, the remote base
branch, Herdr contracts and integrations, installed skills, writable roots,
disposable worktree creation/removal, and orphaned resources. That no
Implementer runs is only a warning. `--live-reviewer` additionally starts a
disposable Reviewer, checks readiness and trust behavior, and closes it; it sends
no review request. If startup needs a human answer, follow the reported pane and
resource information. Never have an agent answer a trust or permission dialog.

### Forgejo setup

Use Forgejo 16.0.0 or later; the local setup checks were exercised on 16.0.3.
Forgejo uses the standard-library HTTP client and does not require `gh` or `fj`.
Prepare ordinary Git access to `origin` separately. An SSH alias supplies the
repository path, not the API host: always pass the instance's explicit base URL.
HTTPS is required except for `http://127.0.0.1`, `http://[::1]`, or
`http://localhost` in local tests. Instance path prefixes are preserved;
queries, fragments, and embedded credentials are refused.

Create each role's token in Forgejo with exactly `write:repository`,
`write:issue`, and `read:user`. Store it as one non-empty line in a regular
`0600` file outside every worktree and the `.agent-squad` control directory.
Do not use a symlink. The CLI stores only the path, checks the file on each
configuration load and token read, and never creates or repairs token files.

Forgejo is implemented and covered by the fake server. One supervised live
review loop with two accounts ran on a local Forgejo 16.0.3 instance, with
Claude Code implementing and Codex reviewing. It covered a blocking review,
verified fixes, an exact-head approval that satisfied a one-approval branch
rule, a merge and cleanup; see the
[#98 record](docs/verification/2026-10-07-issue-98.md). HTTPS and SSH
transport, other Forgejo versions, the opposite agent direction, squash merges
and explicit branch deletion remain **unverified** with two accounts. Grant
the Reviewer account repository write access:

```bash
magi-squad init --forge forgejo --base-url https://forge.example/instance \
  --implementer-account <implementer-login> --reviewer-account <reviewer-login> \
  --implementer-token-file /private/magi-squad/implementer.token \
  --reviewer-token-file /private/magi-squad/reviewer.token
magi-squad doctor
```

Existing configuration is validated and kept; rerunning `init` reports
differences, including the forge fields.
After local validation, Forgejo initialization makes one API read of the
repository with the Implementer token. API requests stay at the configured
base URL; Git continues to use `origin`.

Doctor reports `forge client` with the observed server version, verifies both
token files and logins, reads repository access, and checks Reviewer write
permission. Herdr, skills, Git and orphan-resource checks apply to both forges.
Doctor reports problems without repairing configuration or removing orphaned
resources.

If the forge merges pull requests on its own, for example through a merge
train that leaves alone a PR carrying a hold label, name that label at `init`
with `--pr-hold-label <name>` (stored as `pr_hold_label`). `pr create` then
puts it on every PR it opens, and `doctor` checks that it exists as a
repository label or, on Forgejo, as an organization label of the owner. The
loop still merges with `pr merge`, which ignores the label, and no command
removes it. When `pr create` reports that the label is missing, running the
same command again adds it to that PR.

To list paths of your own whose changes the review-before-merge rule cares
about, add `review_before_merge_paths` to `.agent-squad/config.json` by hand:
an array of Git glob patterns, read from the top of the repository, such as
`["src/auth/**", "migrations/**"]`. Each review records only whether the pull
request touched a file that a pattern matches, beside three built-in groups
of files, in the local event store; a match holds nothing, refuses nothing,
and is shown to no agent. See the path check in
[spec §6.6](docs/magi-squad-spec.md#66-path-check).

By default the Implementer requests a review only once the head's CI checks
have passed. To let each review start while they are still pending, add
`"review_start": "checks_not_failed"` to `.agent-squad/config.json` by hand;
the default is `"checks_passed"`. A check that failed before the review is
still handled first, and the review names each check that must still pass
before the merge, which `pr merge` then insists on. Every review counts towards
`max_review_passes`, also one of a head that later fails its checks.

`pr merge` refuses until the checks have passed at the approved commit. In a
repository that runs no checks on pull requests, it would therefore refuse every
merge: add `"pr_checks": "none"` to `.agent-squad/config.json` by hand there,
after every machine that uses this file has the new CLI, because an older one
refuses the file. The default is `"expected"`. With `"none"`, a check that does
exist still has to pass, and an approval never carries over when the base branch
moves, because nothing would test the combined code.

A pull request starts with a budget of `max_review_passes` reviews, by default
three. When they are used up and you have set no budget on that pull request,
the Implementer may add more without asking you. Two optional fields of
`.agent-squad/config.json` control this; add them by hand, after every machine
that uses this file has the new CLI, because an older one refuses the file:

- `review_extension_step`: how many reviews one extension adds, at least 1. The
  default is 3. The Implementer also recommends this number when it asks you
  for a larger budget.
- `automatic_review_extensions`: how many extensions of one pull request need
  no answer from you. The default is 1. Set it to 0 to be asked every time.

If jobs of your CI can wait a long time for a runner, a run of your own check
script on your machine can stand in for them. Commit an executable script that
runs what your CI runs, and add `local_ci` to `.agent-squad/config.json` by
hand, after every machine that uses this file has the new CLI, because an
older one refuses the file:

```json
"local_ci": {
  "wait_minutes": 5,
  "script": "scripts/ci-local.sh",
  "excluded_paths": ["Dockerfile", "docker/**"]
}
```

When a check has waited for a runner for `wait_minutes`, the Implementer runs
the script with `pr local-ci` on a clean checkout of the exact head, without
asking you each time, and the result goes into a comment on the pull request. A
local pass covers only checks that have not finished: a check that fails on the
forge before the merge still wins. `pr merge` uses a local pass only with
`--accept-local-ci`. The Implementer says before each review whether a local
run is acceptable for the change, and the Reviewer checks that. It is ruled out
when the change touches the script, a CI workflow file, or a file that
`excluded_paths` matches, and when the result depends on the runner's
environment. A local pass never counts at a base update, which is a merge of the
moved base branch into an approved head (see
[Merge and cleanup](#merge-and-cleanup)): the Implementer runs no script there
and waits for the checks on the forge. Keep three things in mind:

- The script runs the pull request's code on your machine with your access.
  The CLI removes the variables `GH_TOKEN`, `GITHUB_TOKEN`,
  `GH_ENTERPRISE_TOKEN`, and `GITHUB_ENTERPRISE_TOKEN` from its environment,
  and nothing else keeps it from credentials on the machine.
- The last 100 lines of its output are published on the pull request, so it
  must print no secret. The full log stays on your machine until the merge.
- A forge that requires passing checks still refuses the merge.

If a suite should also run once after the approval, for example on your own
operating system, commit an executable script for it and add `final_run` to
`.agent-squad/config.json` by hand, again after every machine that uses this
file has the new CLI:

```json
"final_run": {
  "script": "scripts/final-run",
  "skip_paths": ["**/*.md"],
  "skip_exceptions": ["src/**", "tests/**"]
}
```

After an approval and passed checks, the Implementer runs the script with
`pr final-run` on a clean copy of the approved commit, without asking you.
The start and the result go into comments on the pull request, without any of
the script's output. `pr merge` then refuses until this *final run* has passed.
No run is needed when every changed file matches `skip_paths` and none of them
matches `skip_exceptions`, or when only such files changed since a run passed at
an earlier commit. Without `skip_paths` every pull request needs one, and so
does one that changes the script itself. The result still counts after a moved
base was merged into the approved commit. After a failure that the change did
not cause, you decide: one more run, or the merge without a pass. An interrupted
run is repeated without asking you, and the report of the approval names it. As
with `local_ci`, the script runs with your access. Of its environment, only the
four token variables and the variables that point Git at another repository,
such as `GIT_DIR`, are removed. Before you go back to an older CLI, remove
`final_run` from the configuration.

## Upgrade from Agent Squad

Magi Squad was called Agent Squad up to `v0.10.0`. An installed `agent-squad`
package does not become the new one by an upgrade, and both packages own the
command `agent-squad`, so remove the old package first: removing it after the
new one is installed also removes that command.

1. Remove the old package:

   ```bash
   python -m pip uninstall agent-squad
   ```

   For an installation made with `uv tool`, use this command instead:

   ```bash
   uv tool uninstall agent-squad
   ```

2. Install the new package, with the release's version for `<version>`:

   ```bash
   python -m pip install --force-reinstall \
     "magi-squad @ git+https://github.com/MagiLand/magi-squad@v<version>"
   ```

   With `uv tool`, use this command instead:

   ```bash
   uv tool install --force \
     "magi-squad @ git+https://github.com/MagiLand/magi-squad@v<version>"
   ```

3. Run `magi-squad skill install`. It refuses an installed skill that differs
   from the packaged one. Compare each refused skill as the
   [release procedure](docs/release.md#step-5-upgrade-the-installed-cli-and-skills)
   describes, then run `magi-squad skill install --force`.
4. Start a new session for each running Implementer, because agents read their
   skills when a session starts, and run `magi-squad doctor` in each
   repository that uses the tool.

The names of the Implementers change in `v1.0.0`, because the launch command
gives them out:

- An Implementer that runs under the configured name goes on, and so do its open
  pull requests. A new one gets a name such as `implementer-alfa`.
- After that Implementer has exited, the next launch gives such a name. Say
  “Continue issue #N” to the new Implementer for each open issue. Look yourself
  for issues that were started before and have no pull request: nothing lists
  them.
- An `implementer.agent_name` of more than 23 characters must be shortened;
  until then every command refuses the configuration. Exit the Implementer
  first and launch it again afterwards. Each of its open issues then needs
  “Continue issue #N”.

The command `agent-squad` stays as an alias of `magi-squad` in `v1.0.0` and is
removed in the release after it. The Python package has no alias:
`python -m agent_squad` no longer works.

Everything stored under the old name stays and keeps that name: the folders
`.agent-squad/` and `.agent-squad-review/`, the configuration, the recorded
events, and the protocol tag, so pull requests that are open during the
upgrade continue. When a repository is itself renamed on its forge, its events
get a new project identifier, because the identifier is computed from the
configured repository name ([Project identifier](docs/events.md#project-identifier)).

## Work through an issue

Invoke `$squad-implementer` in Codex or `/squad-implementer` in Claude Code and
say “Let's start on issue #42” (use your issue number). The Implementer first
finds out its own name, and tells you which unfinished issues other Implementers
that have exited left behind.
Later instructions about the pull request, such as “check the PR”, go to its
owner. When the owner has exited, say “Continue issue #42” to any Implementer:
it takes the issue over with its worktree and its pull request. When the issue
has no pull request yet, the new owner asks what you had decided about it, and
whether you keep the merge, because, apart from a `START` comment, nothing
records that.

1. The Implementer reads the issue, including comments. An open, specified
   issue with acceptance criteria and no blocking triage labels becomes the
   Task unchanged, unless your start instruction changes scope or requests a
   Task. Otherwise it drafts a Task and asks for approval once. It asks about
   unresolved questions only when the answer would change the result. It also
   asks when a criterion limits existing code, for example by a deadline, and
   it cannot list the places covered or cannot meet the criterion there; a
   wording you approve makes the Task a drafted one.
   Before coding it also asks about a lasting effect that needs your decision
   and has none, such as lost data, a changed design rule, or a changed check
   ([spec §3.8](docs/magi-squad-spec.md#38-lasting-effects)).
2. It creates the issue worktree with `issue start`, which records it as the
   issue's owner. The command refuses while an open issue blocks this one, and
   while the Implementer owns another unfinished issue, unless you explicitly
   tell it to start one more. It then implements, validates, commits, pushes,
   and opens a PR with the copied issue (or approved drafted Task) and report.
   Unless you said “don't merge”, kept the merge, or a hold applies, it records
   your start instruction as a standing instruction to merge when approved.
   After a takeover it records none until you have answered whether you keep the
   merge.
   By default it waits before each review request for the head's checks with
   `pr checks --wait` and fixes a failed check first, or reruns it with
   `pr rerun` when the evidence shows that the change did not cause the
   failure. With `review_start` set to `checks_not_failed`, or with your
   permission for one review of that head, it requests the review while the
   checks are still pending.
3. A fresh Reviewer checks the full PR HEAD SHA against repository standards
   and the effective Task, then publishes its review and inline findings.
   Where the PR changes an instruction file, such as `AGENTS.md`,
   `CLAUDE.md`, or a file below `.claude/`, `.codex/`, or `.agents/`, the
   Reviewer starts with the base's version and reviews the PR's version
   through Git.
4. The Implementer evaluates findings, records dispositions, fixes valid
   problems, validates, and requests a fresh review. Optional suggestions
   remain advisory; each receives a disposition. At the second `NOT FIXED` on a
   fix for the same blocking finding it asks you, before another fix, whether to
   change the criterion, accept what remains, or go on.
5. Decisions and stops come back to you and your answer is recorded on the PR.
   When a lasting effect that needs your decision and has none appears later,
   the Implementer asks you at once, and it starts no review and merges nothing
   before you answer.
   The Implementer and Reviewer apply the
   [review-before-merge rule](docs/magi-squad-spec.md#122-squad-implementer-mandatory-rules)
   to the whole PR: security, irreversible changes, authority changes, new
   dependencies or CI authority, publication or incompatible interfaces, and
   unresolved scope or design choices require your review before merging.
   The Reviewer records a `## Merge hold` with the applicable item and reason.
6. With approval and a standing instruction, the Implementer merges. `pr merge`
   refuses until CI has passed at that exact head, unless, where `local_ci` is
   set, an accepted local pass stands in for its pending checks, or you allowed
   the merge anyway. The Implementer then waits for configured base-push CI,
   and reports the result, cleanup, and optional dispositions. You review
   routine work after merge. A hold or absence of an instruction makes it
   report approval and wait for you. While checks at that head are still
   pending, it reports “approved, checks still pending” at once, and “ready to
   merge” only after they pass, such a local pass stands in for them, or you
   allowed the merge without them. Where `final_run` is set and a final run is
   needed, it starts that run then and reports “approved, final run under way”;
   “ready to merge” and the merge wait until it has passed or you allowed the
   merge without it. Only your merge instruction after seeing a
   hold releases it. The report of an approval and the final report list the
   small harms that a revert would not undo, each as `low` or `medium`.

When a PR uses up its review budget, the Implementer by default extends it once
by three reviews without asking you, unless you have set a budget on the PR
yourself. When the last review asked for
changes, it first looks for a common cause behind the findings so far, checks
the whole PR for similar problems, and fixes them together with the open
findings. It then runs `budget extend`, which records the new budget and the
reason on the PR. A stop for another reason, a question for you, and a second
`NOT FIXED` on a fix for the same blocking finding still come to you at once.

When the budget is used up and no such extension is left, the loop stops and
you choose how it continues: a continuation with a larger budget, after which every pass reviews
the whole PR again; a changed Task with a larger budget, which takes the place
of a closing pass; or a closing pass, which the Implementer recommends unless
it gives a reason not to. It recommends a budget of the reviews used plus
`review_extension_step`, and you can name another number. In a closing pass the Reviewer verifies the fixes and
reviews only the changes since the previous reviewed head. A finding outside
them that would otherwise block stays blocking only when its evidence shows the
defect itself reaching one of four effects: credentials, secrets, tokens, or
forge identities; untrusted text reaching a terminal, a shell, an interpreter,
a query, a file path, or a web page unescaped or unvalidated; a review,
approval, decision, or merge that the rules would refuse; or data, files,
branches, or history deleted or irreversibly changed when the command was not
asked to replace them. Otherwise it becomes an optional *deferred finding*. The
Implementer files a follow-up issue for each deferred finding, and the PR then
waits for your review before merging.

You can withdraw a standing instruction by telling the Implementer not to
merge. A stop or Task amendment cancels it; after your continuation or
amendment is recorded, it is recorded again unless you said otherwise or a
hold applies. The Implementer also withdraws it while a question to you about
a lasting effect is open, and records it again after your answer, unless you
said otherwise or a hold applies. Neither standing instruction nor withdrawal
lifts a stop or answers a pending human decision.

Follow-up work the Implementer finds outside the Task becomes a new issue
through `issue create`, labelled `needs-triage` and opened with the
Implementer's `NOTE` line, except that the follow-ups it accepts for one PR
share one issue, titled `Follow-ups from PR #<PR>`, and a later one is stated
in a comment on that issue while it is open. It waits for your triage; the
Implementer never starts work on it and lists it in its report. The deferred
findings of a closing pass are not among the follow-ups that share an issue.
While the PR is open, leave the title of its follow-up issue, and the `NOTE`
line and the origin line at the top of its body, as they are: the Implementer
finds the issue by them. The repository needs a label named exactly
`needs-triage`; without one the command creates nothing.

After a merge that closes the issue, the Implementer applies the issue-
closing rule your repository documents, if it documents one, through
`issue label`: typically it removes the readiness label from the closed
issue and labels the issues that the merge unblocked. It changes labels
only as that rule states, never removes `needs-triage`, `needs-info`,
`ready-for-human`, or `wontfix`, and lists each change in its final
report. Without a documented rule it says so and changes nothing.

A successful Herdr handoff ends the sending agent's step. It becomes idle;
there is no polling of the receiving agent. The Reviewer posts on the configured forge
before notifying the Implementer, so a missing notification loses no review.
The CLI reads CI results on both forges, and `pr merge` waits for them, but it
does not orchestrate CI or certify that the checks a repository expects ran; the
three exceptions are `pr rerun`, which runs the failed jobs at a commit again,
`pr local-ci`, which runs your own check script on your machine, and
`pr final-run`, which runs a script of yours there after the approval. `status`
reports them under `ci` for the current head, and `pr checks` prints the same
result and can wait for pending checks. `merge_blockers` in `status` lists what
keeps `pr merge` from merging now, the checks and the final run included. With `--merge-commit`,
`pr checks` reads a merged PR's merge commit instead, which is how the
Implementer reads the run that a merge started on the base branch. With
`--failed-logs`, each failed check also carries the last lines of its Actions
job's log, or the reason there is none. On GitHub a workflow run that has not
completed keeps the result `pending` unless a check failed, even when every
check it has created so far has finished, and `unfinished_runs` names it. The
skills act on them: a failed check is a defect unless the evidence shows that
the change did not cause it, the Implementer waits for the push run after a
merge, and by default it waits for a head's checks before requesting review and
the Reviewer does not approve a head with a failed check. In an early start, by
the `review_start` setting or your permission, the review may begin while
checks are pending, and neither a pending check nor a failure that the change
is shown not to have caused holds back the approval; the merge still waits
until the checks pass, unless you allow it without a check that you name. With
`local_ci` set, an accepted local pass may stand in for checks that no runner
has taken, before a review and before the merge. It counts only at the commit
that was reviewed: once the Implementer has merged a moved base branch into an
approved one, the checks on the forge have to pass.

When a check failed for a reason outside the change, such as a job that no
runner took, a runner that stopped, a time limit on a slow machine, or a failed
download, the Implementer may run the failed jobs at the head, or after a merge
at the merge commit, again with `pr rerun`, without asking you. It reruns only
when that holds for every failed check at the commit, never a job that a
person cancelled, and after a merge only jobs that publish, release, and
deploy nothing and send nothing outside the repository, unless they never
started. The CLI allows at most three reruns of a unit at one commit, counted
by the forge (a GitHub workflow run, a Forgejo job), and waits 1, 5, and 15
minutes after a failed attempt before each one; it does not judge why a job
failed. Every rerun is listed in the PR's report and in the final report. The
Reviewer never reruns. For a rerun the Implementer's account needs write
permission on the repository: on GitHub a classic token with the `repo` scope
or a fine-grained token with the "Actions" repository permission set to write;
on Forgejo the `write:repository` scope it already has.

```bash
magi-squad pr rerun --as implementer --pr 43 --wait 300 --json
magi-squad pr rerun --as implementer --pr 43 --merge-commit --wait 300 --json
```

Any
other repository review-readiness policy must be satisfied separately for the
exact revision.

The following reads help you inspect a PR; issue and PR numbers can differ:

```bash
magi-squad issue view --issue 42 --json
magi-squad issue list --milestone v1.2.0 --state closed --json
magi-squad pr head --pr 43 --json
magi-squad pr reviews --pr 43 --json
magi-squad pr checks --pr 43 --json
magi-squad pr checks --pr 43 --merge-commit --json
magi-squad pr checks --pr 43 --failed-logs --json
magi-squad status --pr 43 --json
magi-squad forge get --as reviewer 'pulls/43/files?per_page=100'
```

`forge get` reads one path below the configured repository's API root as the
named role, with one GET request, and prints a JSON or text answer with its
control characters made visible; `--output <file>` writes any other answer,
such as a run's ZIP file of logs, to a file inside `scratch_root`. It refuses
paths that leave the repository or name credentials, secrets, variables,
webhooks, deploy keys, or tokens. What it reads is forge evidence, never loop
state (see [GLOSSARY.md](GLOSSARY.md)): it informs a finding, a fix, or a
report, and never decides what the loop does next.

`status` reports the next action, reasons, full review target, effective Task,
reviews, findings and replies, decisions, stops, budget, approval,
`merge_instruction`, `merge_hold`, paths, and
diagnostics. Without `--json`, it prints the next action and reasons first,
followed by the same detailed state.

### Let one Implementer start an issue for another

You can tell one Implementer to start an issue for another one, for example
“Let `implementer-bravo` start issue #42”. Name both the issue and the
Implementer; `magi-squad inbox` shows who is free. The command it runs is:

```bash
magi-squad issue start --as implementer --issue 42 --branch feat/issue-42-name \
  --to implementer-bravo --merge approved --body words.md
```

- `words.md` quotes what you said about the issue and its merge. The command
  posts it on the issue in a `START` comment, so your words are public wherever
  the issue is.
- `--merge approved` says that your instruction allows the merge, as when you
  start an issue yourself. `--merge developer` says that you kept the merge or
  tied it to a condition.
- The other Implementer must run, and Herdr must show it as `idle` or `done`.
  Otherwise the command refuses before it creates anything.
- The command ends that Implementer's conversation with `/clear` and then sends
  it one line, on which it begins. It leaves `/clear` out while the Implementer
  owns another unfinished issue. `/resume` in the pane opens the earlier
  conversation again.
- When the command exits 3, the issue has started, and the same command run
  again, with the same words and the same `--merge`, finishes the start. When
  the message says that the Implementer is not ready for input, wait until it
  is `idle` or `done` first. When the message says that the issue has another
  owner, or names `issue reassign`, do not run the command again.
- When the Implementer has not begun, although the command succeeded, run the
  same command again as well. The inbox shows such an issue.

The other Implementer takes from your words only that it starts the issue and
whether it merges it. For anything else, such as a lasting effect, it asks you.
An Implementer that owns more than one unfinished issue reads its inbox before
it becomes idle.

### Let a Coordinator assign the issues

A Coordinator is an optional agent that starts the next ready issue whenever an
Implementer is free, so that you do not start each issue yourself. It only
assigns issues. It writes no code, launches no Reviewer, merges nothing, and
answers no question for you.

Add it to `.agent-squad/config.json` by hand, after every machine that uses this
file has the new CLI, because an older one refuses the file:

```json
"coordinator": {
  "agent_name": "coordinator",
  "kind": "claude"
}
```

`agent_name` is its whole name in Herdr. It must not be a name that an
Implementer can have, and must not begin with `reviewer-`. `kind` is `claude` or
`codex`. Run `magi-squad skill install` again, because the Coordinator has a
skill of its own. Then type in a free shell pane in the primary checkout:

```bash
magi-squad coordinator launch
```

The pane may be in the Herdr session of the Implementers or in another one.
Native agent arguments go after `--`. Launch the Implementers too, each in its
own pane. In the Coordinator's pane, invoke `/squad-coordinator` in Claude Code
or `$squad-coordinator` in Codex, name the work, and say whether merges are
allowed, for example:

```text
/squad-coordinator Work through the milestone v1.0.0. Merges are allowed.
```

- One instruction can cover many issues: a milestone, a label, or a list of
  numbers. When you allow merges, a pull request without a hold can reach the
  base branch without a question to you about that issue. A held one still waits
  for you.
- Your words are quoted on each issue that it starts, so they are public
  wherever the issue is.
- It starts only an issue that is open, carries `ready-for-agent`, has no open
  blocker, and belongs to nobody. The lowest number goes first unless you give
  an order. It remembers the others and starts them once they are ready.
- It does not look at the assignees of an issue. Do not leave `ready-for-agent`
  on an issue that somebody works on by hand.
- An Implementer tells it after each merge, and when it waits for you. The
  Coordinator then names who waits and in which pane. Answer in that
  Implementer's pane, not in the Coordinator's.
- A new issue clears the conversation of its Implementer, and with it the final
  report of the issue before. The Coordinator lists each merged pull request,
  and `/resume` in that pane opens the earlier conversation again. After a pull
  request that delivered only a part of an issue it may have to ask you for the
  number.
- You can write to it at any time: name more work, change the order, or stop it.
  You can also start an issue directly in an Implementer's pane, as before.
- Do not leave text that you typed and did not send in its pane, because it is
  joined with the next line that an Implementer sends.
- Its instruction exists only in its conversation. After it has exited, or after
  `/clear` or `/new`, the issues that run go on, and nothing new starts until you
  give the instruction again. Launch it again after it has exited. When you think
  that a line was lost, write it a message such as “go on”.

To go back to an older CLI, or to work without a Coordinator, remove
`coordinator` from the configuration.

## PR conventions and recovery

The [PR conventions](docs/magi-squad-spec.md#7-pull-request-conventions)
define the exact grammar. In summary:

- PR bodies contain `## Task` and `## Implementation report`.
- Formal reviews begin with `AGENT_SQUAD/0.5.0 REVIEW`, identify full head and
  base SHAs, and use `approved`, `changes_requested`, or `needs_human`.
- Findings have PR-wide `REV-<n>` identifiers and `blocking` or `optional`
  severity. The Implementer replies with `thread reply --disposition fixed
  --sha <full-sha>`, `--disposition rejected`, `--disposition evidence`,
  `--disposition decided --decision <id>`, or `--disposition needs-human`;
  the Reviewer records verification with `--verification`. The CLI writes the
  tagged first line and refuses a body file that begins with one. The comment
  that `issue start` posts on an issue for another Implementer begins with
  `AGENT_SQUAD/0.5.0 START`; it counts only for that issue's owner, and only for
  the start and the merge. Resolving a
  GitHub thread alone does not settle its finding.
- Agents supply review sections, dispositions, verifications, and standing
  merge instructions as command options and prose files; the CLI composes the
  protocol text stored on the forge (`review post --summary`,
  `--verified-dispositions`, and optional section files; `decision post
  --merge-instruction record|withdraw`, `--kind`, and `--recommendation`). The
  Reviewer names the checks that must pass before the merge with `review post
  --required-check`, and says with `--local-ci` whether a local run is accepted.
- `DECISION` records human choices, Task amendments, or review-budget
  extensions, plus standing merge instructions and withdrawals. Every other
  decision names its kind (`task-approval`, `task-amendment`, `continuation`,
  `budget`, `hold-release`, `answer`, `closing-pass` for a closing pass after a
  budget stop, `ci-exception` for a merge that you allow although named checks or
  the final run have not passed, `final-run` for one more final run after a
  failure, or `finding` for a decision on a finding) and whether you
  followed the agent's recommendation (`followed`, `changed`, `none`); the CLI
  writes both into a `Decision record` line and `status` reports them.
  `STOPPED` halts automatic review until a later authorized continuation;
  standing merge instructions and withdrawals, `task-approval`, `hold-release`,
  `ci-exception`, `final-run`, and a decision on a finding cannot provide that
  continuation.
  A new commit or Task amendment invalidates the earlier approval. The one
  exception is a base update, a commit that only merges the moved base branch
  (see [Merge and cleanup](#merge-and-cleanup)).
- `AGENT_SQUAD/0.5.0 EXTENDED budget=<n>` records that the Implementer extended
  the review budget to `<n>` without asking you. `budget extend` writes it, and
  it counts only from the Implementer's account. It is not a decision of yours:
  it lifts no stop and answers no question. `status` lists each one under
  `extensions`.
- `AGENT_SQUAD/0.5.0 FINAL_RUN head=<full-sha> result=<started|passed|failed>`
  records the start or the result of a final run, with the script's path below
  it. `pr final-run` writes it, and it counts only from the Implementer's
  account. `status` reports what follows from these comments under `final_run`.

Forge writes require `--as implementer` or `--as reviewer`, subject to the
command's role. GitHub tokens are selected only for the child process; Forgejo tokens are
read from the configured role files for authenticated HTTP requests. The CLI
does not change `gh`'s active account or expose a token. Read commands default to
the Reviewer in its review worktree and to the Implementer elsewhere.

`magi-squad inbox` shows what every unfinished issue waits for: its Implementer,
the Reviewer, or you. It also names each Implementer whose pane somebody should
look at, because it is idle although its issue waits for it. Say **“check your
inbox”** to an Implementer to have it go on with its own issues.

If the workflow appears stalled, tell the Implementer **“check the PR”**. With
several Implementers, tell the PR's owner, which `status` reports as
`implementer`; any other one refuses. When the owner has exited, say
**“Continue issue #N”** to any Implementer, with the issue's number. It takes the
issue over, which works only while no agent with the owner's name works in this
repository. To move an issue whose owner still runs, tell an Implementer to run
`issue reassign` with `--to` and the new owner's name. To give up an issue
before its merge, tell its owner to remove the issue worktree; until then the
issue counts as unfinished.
The Implementer reconstructs the next action through `status`; terminal recollection is
not the authority. When startup reports `agent_not_ready` (exit 3) and retains
the Reviewer name, answer the dialog in person, then instruct the Implementer
to use `reviewer adopt --pr <N>`. In the [issue #100 trial](docs/verification/2026-09-30-issue-100.md),
Herdr 0.9.3 classified Codex's trust prompt as `unknown`; startup timed out
and removed the name, so adoption could not recover it. After the person
answered trust and exited Codex to the shell, guarded `reviewer close`
succeeded and a fresh launch worked. Retain resources when cleanup refuses;
do not resend the request or bypass the occupant check.

If GitHub rejects a batch review, the full findings are published before
individual roots are attempted. `status` reports missing roots and the review
ID. `thread open` can restore a finding from PR data, and
`review post --resume <review-id>` completes that publication without creating
a second review. See the [command table](docs/magi-squad-spec.md#102-command-table)
for the required arguments; repeating plain `review post` creates a new review.

Forgejo posts the review body first, followed by each finding root. An empty
`diff_hunk` in the root read-back leaves the finding unanchored; `thread open`
recovers it at a valid location. Interrupted publication uses the same
`review post --resume <review-id>` flow and original section and thread files.
`thread resolve` is unsupported on Forgejo and returns exit 1. Reviewer
verification replies settle findings without changing forge thread state.

A pending review draft on the posting account blocks Forgejo `review post`
with exit 4 and the `pending_draft` gate. Inspect the named draft before
explicitly discarding it. Reissue the complete publication command with
`--discard-draft <review-id>` (and `--resume <published-review-id>` when
recovering an interrupted publication). Only the selected account's exact
pending draft can be deleted; unrelated or submitted reviews are refused.
The flag is unsupported on GitHub. Never discard a person's work implicitly.

| Exit | Meaning | Next step |
| --- | --- | --- |
| 0 | Success | Follow the reported next action. |
| 1 | Validation, Git, forge, or Herdr failure; also a PR without an owner, an owner that does not run, an Implementer whose own name cannot be found, or a check of `implementer launch` that fails | Read the error and recheck state before retrying. When the owner has exited, say “Continue issue #N” to any Implementer. A PR has no owner when no ownership record or more than one names it: inspect the worktrees that the error lists. |
| 2 | Command usage error | Correct the arguments. |
| 3 | Resources retained or a partial step needs attention, such as an issue worktree without its ownership record, an ownership record that is not valid, or an issue that was started for another Implementer without reaching it | Inspect the reported paths/pane; preserve them until resolved. For a start that did not reach the other Implementer, run the same command again; when the message says that the Implementer is not ready for input, wait until it is `idle` or `done` first; when it says that the issue has another owner, or names `issue reassign`, do not run it again. Until a missing ownership record is written, the issue belongs to the bare prefix; `issue reassign` writes it, and leaves one that is not valid alone. |
| 4 | Protocol gate refused the action, `issue start` refused a blocked issue, an Implementer that owns an unfinished one, or a start for an Implementer that is not ready for input, `issue reassign` without `--to` refused because the owner has not exited or the record changed meanwhile, `pr rerun` refused a rerun, `budget extend` refused an extension, or `pr local-ci` refused a local run or posted no result because the head moved or the PR was closed, or `pr final-run` refused a final run | Address the stated decision, budget, disposition, or approval gate; for `issue start`, close the blocking issue or remove the dependency on the forge, finish the unfinished issue or accept it with `--accept-unfinished`, or wait until the other Implementer is `idle` or `done`; for `issue reassign`, go on with the owner that the error names, or have the issue moved with `--to`; for `pr rerun`, an error that begins `not yet:` means wait and run it again, and any other names why no rerun may be sent; for `budget extend`, the error names each reason, and `status` gives the next action; for `pr local-ci`, `not yet:` means that no check has waited long enough, and any other error names each reason; for `pr final-run`, the error names each reason, such as a check that has not passed or a failed run that you have not answered yet. |

## Command reference

Use `magi-squad <command> --help` for all required arguments. The
[full command table](docs/magi-squad-spec.md#102-command-table) defines
role restrictions and forge-specific behavior; this inventory covers every
shipped command path.

| Commands | Purpose |
| --- | --- |
| `init`, `doctor`, `skill install` | Configure the consuming repository, diagnose prerequisites, install role skills. |
| `issue view`, `issue list`, `issue comment`, `issue create`, `issue label` | Read the governing issue, comments, labels, milestone, dependencies, and configured paths; list a milestone's issues, issues with given labels, or issues in a state, each closed issue with the merged pull requests the forge links to it as closing it; post a marked Implementer note, such as a root cause, on an open issue; file follow-up work as a new issue labelled `needs-triage`, except a later follow-up of a PR, which goes into a comment on that PR's open follow-up issue; add or remove existing labels on an issue to apply a closing rule the repository documents, never removing `needs-triage`, `needs-info`, `ready-for-human`, or `wontfix`. |
| `implementer launch`, `implementer name` | Start an Implementer under a free name in the Herdr pane where you type the command; print the name of the Implementer that runs the command, its own unfinished issues, and the unfinished issues whose owner has exited. Neither calls the forge. |
| `issue start`, `issue reassign` | Create the worktree and branch of an issue and record which Implementer owns it; take over an issue whose owner has exited, or, with `--to`, record another owner. Both use the Implementer account; an Implementer runs them, and the Coordinator runs only the start for another agent. Neither writes to the forge, except that `issue start` with `--to`, `--merge`, and `--body` starts the issue for another Implementer and posts your words on it. |
| `coordinator launch`, `coordinator notify` | Start the configured Coordinator in the Herdr pane where you type the command; send the Coordinator the one line that says that an issue was merged or that its Implementer waits for you, which an Implementer runs. Neither calls the forge. |
| `inbox` | Show what the unfinished issues of each Implementer wait for, and which Implementer is free; with `--wait-free <seconds>`, wait first until those without an unfinished issue have finished their work. Reads only. |
| `pr create`, `pr report` | Publish the Task and implementation report, ending with `Closes #<issue>`, or with `Ref #<issue>` under `pr create --partial --task <file>` for a PR that delivers part of an issue and leaves it open; update the report on an open PR, keeping that footer. |
| `pr head`, `pr reviews`, `pr checks`, `status` | Read exact revision identities, reviews, CI results at the PR head or a merged PR's merge commit, and derived workflow state. |
| `pr rerun` | Run the failed CI jobs at a PR's head or a merged PR's merge commit again, at most three times per unit at one commit and only after the waits after a failed attempt; Implementer only. |
| `pr local-ci` | Run the repository's own check script (`local_ci`) on a clean checkout of a PR's exact head, once a check has waited long enough for a runner, and post the result as a comment; `--check` only says whether a run is possible and why not; Implementer only. |
| `pr final-run` | Run the repository's own script (`final_run`) on a clean copy of the approved commit, after the approval and once nothing but a hold or a moved base stands in the way, and post the start and the result as comments; Implementer only. |
| `forge get` | Read one path below the configured repository's API root as forge evidence, as the named role, printing JSON or text with control characters made visible or writing the answer's bytes to a file inside `scratch_root`. |
| `pr merge`, `pr cleanup` | Merge an approved revision and verify integration and owned cleanup; finish a merge that `pr merge` started but could not complete, or one the forge made without `pr merge`. |
| `review-worktree create`, `review-worktree remove` | Manage the detached checkout for one exact revision. `review-worktree remove` asks no Herdr session and deletes the checkout also while a Reviewer works in it. |
| `reviewer launch`, `reviewer adopt`, `reviewer close` | Start a fresh Reviewer, adopt after a human startup answer, or close owned resources. The launch closes the Reviewers that the PR still has for its other heads, and lists those that it closed and those that it left. |
| `review post` | Publish or resume the formal review and findings. |
| `thread open`, `thread reply`, `thread resolve` | Recover an anchor, post a disposition or verification, resolve a supported forge thread. |
| `decision post`, `stop post` | Record Developer authority or stop the review loop. |
| `budget extend` | Extend a used-up review budget by `review_extension_step` without a Developer decision, when `status` reports `checkpoint`; Implementer only. |
| `handoff review-result`, `handoff stopped` | Deliver fixed notifications after the corresponding forge record exists. |
| `events report` | Print review-loop figures from the local event store: one row per recorded pull request and one set of totals, for the configured repository or, with `--all-projects`, for every project. You run it, or an agent you ask; no skill uses it. |

The [end-to-end example](docs/magi-squad-example.md) shows publication,
approval, recovery, and merge.

## Merge and cleanup

Under your standing instruction or a later merge instruction, the Implementer
runs this from the primary checkout:

```bash
magi-squad pr merge --as implementer --pr 43
```

The command verifies current approval, refuses until the checks at that commit
have passed, guards the merge with the full head, and uses the configured
`merge` or `squash` method. If the base branch moved, it refuses. Under a
standing or explicit merge instruction, and once any hold is released, the
Implementer merges the base into the PR branch, validates, and pushes. When
Git's default text merge of the two has no conflict and the new head has
exactly its content, the new head is a *base update*. Merge drivers,
attributes, and settings change nothing about that: a merge that only
`merge=union` makes clean is none, and one where `-merge` forced a resolution
by hand can be one. Your release of a hold and the approval count for it too,
no review is used, and only the checks at the new head still have to pass, and a
final run if one is needed and has not passed yet. This holds as often as the
base moves. Two changes that merge cleanly but contradict each other are then
merged unless a check finds it. `status` shows in
`approval` which commit was reviewed, the base updates since then, and why an
approval did not carry over. It never does with `"pr_checks": "none"`, or with
a Git older than 2.38. Any other new head is reviewed. When the review budget
is then used up, the Implementer extends it as described above while an
automatic extension is available, and otherwise asks you. It also asks you when
resolving a conflict needs a choice outside the Task. When you update the
branch on the forge yourself, it asks before it moves its worktree to that
commit. Only your explicit acceptance permits `--accept-moved-base`. A
latest-review hold also refuses merge; only your instruction after seeing that
hold permits `--accept-merge-hold`, and the Implementer first records your
release as a `hold-release` decision: the flag is refused without one newer
than the latest review.

Only you can allow a merge although a check failed, was skipped after the review
required it, or is still pending, or although the results cannot be read or no
check is found. The Implementer records your words as a `ci-exception` decision
that names the commit and each entry you allowed, and then passes
`--accept-ci-exception`. Another check that fails later still refuses the merge,
and so does a new commit; your standing instruction is never such a permission.
Where `local_ci` is set, `--accept-local-ci` uses an accepted local pass for
checks that no runner has taken. Where `final_run` is set, the command also
refuses while a final run is needed and has not passed. A `ci-exception` that
names it allows the merge anyway, also after a further base update, until
another final run gives a result. No flag relaxes other checks. A merge that you
make on the forge itself is not held back: for that, make the checks required
there.

Merge commits are checked by ancestry; a squash on an unmoved base is checked
by tree identity. Squash after accepting a moved base cannot use that tree
check and retains resources when integration cannot be verified.

After verified integration, the command removes only its owned implementation
branch/worktree, Reviewer resources, and per-PR and per-issue scratch
directories. On GitHub, when the repository deletes merged head branches
automatically, it first waits up to 30 seconds for that deletion and deletes
the branch itself only if GitHub has not. It confirms the remote branch is
absent, then removes its local `refs/remotes/origin/<branch>` only if that ref
still equals the approved head.
A changed ref or uncertain remote result retains resources and is reported.
A worktree that holds another Git worktree of the repository stays too, also
when the inner one is clean. The command names both; remove or move the inner
one, and `pr cleanup` (below) finishes.
After cleanup, even if some resources were retained, the command
fast-forwards the primary checkout to the exact verified base commit when the
PR targets the configured base branch, that branch is checked out, and tracked
files have no staged or unstaged changes. It reports the starting and target
commits and whether the checkout was fast-forwarded, was already up to date,
was skipped, or Git refused. Another PR base branch, another checked-out
branch, detached `HEAD`, or tracked changes cause a skip. Git refuses
divergent history (`--ff-only`) and untracked files the update would
overwrite; `--no-overwrite-ignore` extends that protection to ignored files.
A skip or refusal leaves the merge/cleanup exit status unchanged and includes
the reason. A fallback command is supplied only when both the PR and checkout
use the configured base branch. The Implementer reports the result and never
runs the fallback command itself.
The command never switches branches, creates a local merge commit, runs
`git clean`, or removes an unrelated worktree.

Before it sends the merge request, `pr merge` saves the identities cleanup
needs in a merge record in the repository's common Git directory: the
approved head, both branches, the merge method, and the issue number. If the
merge outcome is unknown, integration could not be verified, or a cleanup step
failed, the result names the command that finishes the job:

```bash
magi-squad pr cleanup --as implementer --pr 43
```

It never merges again. It verifies integration against the recorded head,
runs the remaining cleanup steps with the same guards (a resource that is
already gone counts as done), fast-forwards the primary checkout, and deletes
the record once every step succeeded. The Implementer runs it once without
asking and reports a second failure to you.

The same command finishes a PR that the forge merged without `pr merge`, for
example through a merge train. It proves from the implementation ownership
record that the PR is the loop's own, verifies that the merge commit contains
the local head (by ancestry, or for a squash onto an unmoved base by tree
identity, the last pushed head, and the merge commit's parent), writes a merge
record, and runs the same cleanup steps, including
closing any Reviewer still working on the PR. Its result carries
`merged_outside_pr_merge: true`, `approved_head`, and `merged_head`, and the
Implementer reports to you that the PR was merged outside the loop and whether
the merged source was the approved head. There `approved_head` is the commit
that was reviewed; when the merged one differs from it only by base updates, the
report says so.

## What the tool records locally

Every `magi-squad` run, except `--help` and `--version`, appends one line to
a monthly file under `$XDG_STATE_HOME/agent-squad/events/`, which defaults to
`~/.local/state/agent-squad/events/`. The line holds the command name, the
`--as` role, the `--pr` and `--issue` numbers, the exit code, the duration,
the tool version, and a short hash that identifies the configured repository
without naming it. It never holds a title, body, path, branch name, account
name, or commit id. The records exist so that agents can measure how the tool
is used across repositories; nothing is sent anywhere, and nothing treats
them as authority. The one command that reads them, `magi-squad events
report`, prints review-loop figures from them ([Report](docs/events.md#report)).

`doctor` reports whether the directory is writable. A store that cannot be
written never changes a command's output or exit code. To turn recording off,
set `AGENT_SQUAD_EVENTS=off` in the environment. The
[event store reference](docs/events.md) defines every field.

## Verify this project

```bash
make venv
make check
make test
make lint
make smoke
make doctor
```

`make venv` needs [`uv`](https://docs.astral.sh/uv/). It creates `.venv` with
Python 3.11, which CI's pull-request jobs use, and installs setuptools so the
packaging test runs instead of being skipped. It also installs the
pycodestyle version that CI pins for `make lint`, which checks PEP 8. When
`.venv` exists, the other targets use its interpreter; set `PYTHON` to choose
another one.

`make test` runs each `test_*.py` file under `tests/` in its own
`python -m unittest` process, as many at a time as the machine has CPUs;
`make test JOBS=<n>` sets that number, and `JOBS=1` runs one file at a time.
It prints a line for each file as it finishes, the complete output of every
failed file, and a summary in unittest's `Ran <n> tests in <s>s` form.
`python -m unittest discover -s tests` runs the same tests serially in one
process.

`make check` is the shorter check before a push. It runs `make lint`, and then
every test file under `tests/unit/` and each test file under
`tests/integration/` that differs from the merge base of `HEAD` and
`origin/main`, whether the change is committed or not. It needs `origin/main`,
and it takes `JOBS` as `make test` does. CI runs the whole suite on every pull
request.

The automated suite runs the twelve-step smoke scenario twice, on fake GitHub
and on a loopback fake Forgejo server, each with two accounts. Both use
temporary repositories and fake Herdr; they never call models or a real forge.
Source-export smoke runs both forges without `.git`; CI runs that duplicate
export run on every pull request.
`make doctor` checks your real configured environment. Live reviews, decisions,
and merges are separate evidence in [workflow verification](docs/workflow-verification.md).
Magi Squad's own implementation PRs use this review loop, and so do its
release pull requests; the [release procedure](docs/release.md) describes a
release from its issue to the published release page. Release acceptance
remains a separate Developer decision based on the recorded live-trial evidence.

Licensed under [Apache 2.0](LICENSE).
