"""Exact PR grammars and pure derivation of review authority."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
import json
import re
from typing import Callable

from .forge import (
    Comment, Evidence, ReviewState, Snapshot, requested_state, visible,
)
from .initialization import (
    MagiSquadError, Configuration, Worktree, decode_json, validate_script,
)

PROTOCOL_VERSION = "0.5.0"
TAG = f"AGENT_SQUAD/{PROTOCOL_VERSION}"
MERGE_INSTRUCTION = "Standing merge instruction: merge when approved."
MERGE_WITHDRAWAL = "Standing merge instruction withdrawn."
SHA = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
NUMBER = r"[1-9][0-9]*"
# Herdr's rule for the name of an agent (§8.1).
AGENT_NAME = r"[a-z][a-z0-9_-]{0,31}"
FINDING_ID = rf"REV-{NUMBER}"
# The decision record line of §7.6: body text the CLI composes, not a
# tagged line, so the DECISION header and the protocol tag stay unchanged.
DECISION_RECORD = "Decision record"
# The --kind values of a general decision.
GENERAL_KINDS = (
    "task-approval", "task-amendment", "continuation", "budget",
    "hold-release", "answer", "closing-pass", "ci-exception", "final-run",
)
# Records, like standing instructions: they lift no gate (§7.6).
RECORD_KINDS = ("task-approval", "hold-release", "ci-exception", "final-run")
RECOMMENDATIONS = ("followed", "changed", "none")
RECORD_LINE = re.compile(
    rf"{DECISION_RECORD}: kind=(?P<kind>finding|"
    + "|".join(GENERAL_KINDS)
    + r") recommendation=(?P<recommendation>"
    + "|".join(RECOMMENDATIONS)
    + r")"
)
# The line under the record line of a ``ci-exception`` (§7.6, #272): a JSON
# object with the head and the CI entries that the Developer allowed.
CI_EXCEPTION = "CI exception: "
# The line under a ``FINAL_RUN`` line, a JSON object with the script that ran,
# and the line under the record line of a ``final-run`` decision, one with the
# head at which the Developer allowed another run (§7.1, §7.6, #273).
FINAL_RUN = "Final run: "
FINAL_RUN_PERMISSION = "Final run permission: "
# The two lines that ``review post`` writes first in ``## Evidence`` (§7.3,
# #272): the names of the checks that must pass before the merge, as a JSON
# list, and whether the Reviewer accepts a local CI run.
REQUIRED_CHECKS = "Required before merge:"
LOCAL_CI = "Local CI:"
LOCAL_CI_ANSWERS = ("accepted, ", "not accepted, ")
# The entries of ``merge_blockers`` that a ``ci-exception`` can cover (§7.10),
# with the fields that tell two entries of a kind apart: those that come from
# the checks, and that of the final run (#273).
CI_ENTRY_FIELDS = {
    "ci_check": ("name", "result"),
    "ci_run": ("id",),
    "ci_unavailable": (),
    "ci_none": (),
    "required_check": ("name", "result"),
    "final_run": ("result",),
}
# The line under a deferred finding's finding line (#197): body text that
# review post composes from a --threads entry's ``deferred`` field, not a
# tagged line.
DEFERRED_LINE = "Deferred by the closing pass."
# pr create's first Task line for an issue copied without rewording.
COPY_SENTENCE = (
    'This Task is issue #{number}, "{title}", copied without rewording.'
)
COPY_PATTERN = re.compile(
    rf'This Task is issue #{NUMBER}, "(?s:.*)", copied without rewording\.'
)
VERDICTS = ("approved", "changes_requested", "needs_human")
DISPOSITIONS = ("fixed", "rejected", "evidence", "decided", "needs-human")
# The dispositions that change no code: a review of the same head is allowed
# when every open blocking finding carries one of them (§7.5, #225).
NO_FIX_DISPOSITIONS = ("rejected", "evidence", "decided")
VERIFICATIONS = {
    "fixed": "VERIFIED fixed",
    "rejection-accepted": "VERIFIED rejection accepted",
    "evidence-accepted": "VERIFIED evidence accepted",
    "decision-applied": "VERIFIED decision applied",
    "not-fixed": "NOT FIXED",
}
PREFIXES = ("AGENT_SQUAD/", "[REV-", "DISPOSITION", "VERIFIED", "NOT FIXED")
# pr create's last body line: Closes for a whole delivery, Ref for a partial.
FOOTER = re.compile(
    rf"^(?P<word>Closes|Ref) #(?P<issue>{NUMBER})[ \t]*$", re.MULTILINE
)
# The nine default closing keywords of GitHub and Forgejo.
CLOSING_KEYWORD = r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)"
PATTERNS = {
    "review": re.compile(
        rf"{re.escape(TAG)} REVIEW pr=(?P<pr>{NUMBER}) head=(?P<head>{SHA})"
        rf" base=(?P<base>{SHA})"
        r" verdict=(?P<verdict>approved|changes_requested|needs_human)"
    ),
    "decision": re.compile(
        rf"{re.escape(TAG)} DECISION finding=(?P<finding>{FINDING_ID}|none)(?:"
        rf" budget=(?P<budget>{NUMBER}))?"
    ),
    "stop": re.compile(
        rf"{re.escape(TAG)} STOPPED head=(?P<head>{SHA})"
        r" reason=(?P<reason>budget|repeat|scope|design|ambiguity|judgement)"
    ),
    # The result of a local CI run at one head (§7.1, #236).
    "local_ci": re.compile(
        rf"{re.escape(TAG)} LOCAL_CI head=(?P<head>{SHA})"
        r" result=(?P<result>passed|failed)"
    ),
    # The start or the result of a final run at one head (§7.1, #273).
    "final_run": re.compile(
        rf"{re.escape(TAG)} FINAL_RUN head=(?P<head>{SHA})"
        r" result=(?P<result>started|passed|failed)"
    ),
    # An automatic extension of the review budget (§7.1, #241).
    "extension": re.compile(
        rf"{re.escape(TAG)} EXTENDED budget=(?P<budget>{NUMBER})"
    ),
    "note": re.compile(rf"{re.escape(TAG)} NOTE role=(?P<role>implementer)"),
    # The start of an issue that one agent assigned to an Implementer, and
    # whether the Developer allowed the merge (§7.1, #249).
    "start": re.compile(
        rf"{re.escape(TAG)} START implementer=(?P<implementer>{AGENT_NAME})"
        r" merge=(?P<merge>approved|developer)"
    ),
    "finding": re.compile(
        rf"\[(?P<finding>{FINDING_ID})\]"
        r"\[(?P<severity>blocking|optional)\]"
        r"\[(?P<category>[a-z][a-z0-9-]*)\]"
        r" (?P<title>[^\r\n]+)"
    ),
    "disposition": re.compile(
        r"DISPOSITION (?:(?P<fixed>fixed)"
        rf" (?P<sha>{SHA})|(?P<rejected>rejected)|"
        rf"(?P<evidence>evidence)|(?P<decided>decided)"
        rf" (?P<decision>{NUMBER})|"
        r"(?P<needs_human>needs-human))"
    ),
    "verification": re.compile(
        r"(?P<verification>VERIFIED fixed|VERIFIED rejection accepted|"
        r"VERIFIED evidence accepted|VERIFIED decision applied|NOT FIXED)"
    ),
}
LIST_PATTERN = re.compile(
    rf"(?P<finding>{FINDING_ID}) \[(?P<severity>blocking|optional)\]"
    r" (?P<title>[^\r\n]+)"
)


@dataclass(frozen=True)
class TaggedLine:
    kind: str
    fields: dict[str, str]


def first_line(body: str) -> str:
    return body.partition("\n")[0]


def parse_line(line: str) -> TaggedLine | None:
    for kind, pattern in PATTERNS.items():
        match = pattern.fullmatch(line)
        if match and (kind != "finding" or match["title"].strip()):
            return TaggedLine(
                kind,
                {k: v for k, v in match.groupdict().items() if v is not None},
            )
    if line.lstrip().startswith(PREFIXES):
        raise MagiSquadError(f"malformed tagged line: {line}")
    return None


def render_line(kind: str, **fields: object) -> str:
    if kind == "review":
        line = (
            f'{TAG} REVIEW pr={fields["pr"]} head={fields["head"]}'
            f' base={fields["base"]} verdict={fields["verdict"]}'
        )
    elif kind == "decision":
        line = f'{TAG} DECISION finding={fields["finding"]}'
        if fields.get("budget") is not None:
            line += f' budget={fields["budget"]}'
    elif kind == "stop":
        line = f'{TAG} STOPPED head={fields["head"]} reason={fields["reason"]}'
    elif kind in ("local_ci", "final_run"):
        line = (
            f'{TAG} {kind.upper()} head={fields["head"]}'
            f' result={fields["result"]}'
        )
    elif kind == "extension":
        line = f'{TAG} EXTENDED budget={fields["budget"]}'
    elif kind == "note":
        line = f'{TAG} NOTE role={fields["role"]}'
    elif kind == "start":
        line = (
            f'{TAG} START implementer={fields["implementer"]}'
            f' merge={fields["merge"]}'
        )
    elif kind == "finding":
        line = (
            f'[{fields["finding"]}][{fields["severity"]}]'
            f'[{fields["category"]}]'
            f' {fields["title"]}'
        )
    elif kind == "disposition":
        line = f'DISPOSITION {fields["disposition"]}'
        for name in ("sha", "decision"):
            if fields.get(name) is not None:
                line += f" {fields[name]}"
    elif kind == "verification":
        line = VERIFICATIONS.get(str(fields["verification"]), "")
    else:
        raise MagiSquadError(f"cannot compose {kind} header")
    parsed = parse_line(line)
    if parsed is None or parsed.kind != kind:
        raise MagiSquadError(f"invalid {kind} header")
    return line


def is_note(body: str) -> bool:
    """Report whether a comment opens with the Implementer's NOTE line."""
    try:
        parsed = parse_line(first_line(body))
    except MagiSquadError:
        return False
    return parsed is not None and parsed.kind == "note"


def start_text(text: str) -> str:
    """The words of a ``START`` as they are posted and compared: with LF
    line ends, and without white space at the two ends (#249)."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def read_start(comment: Evidence, implementer: str) -> dict | None:
    """What a valid ``START`` says: ``implementer``, ``merge``, and
    ``text``, the words below the line; null for any other comment (§7.1).

    Only the Implementer identity posts one. A login in
    ``developer_accounts`` does not make a comment count.
    """
    if comment.author.casefold() != implementer.casefold():
        return None
    line, _, text = comment.body.partition("\n")
    try:
        parsed = parse_line(line)
    except MagiSquadError:
        return None
    if parsed is None or parsed.kind != "start":
        return None
    return {**parsed.fields, "text": start_text(text)}


# A review's last section: it runs to the end of the body, so a level-2
# heading after it is entry text, not a section (#197).
FALLBACK = "Unanchored findings"


def fence_marker(text: str, fence: str | None) -> str | None:
    """The open code fence after ``text``, given the one before it."""
    marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", text)
    if marker is None:
        return fence
    if fence is None:
        return None if (
            marker[1][0] == "`" and "`" in marker[2]
        ) else marker[1]
    if (marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
            and not marker[2].strip()):
        return None
    return fence


def headings(
    body: str, stop_at: str | None = None,
) -> list[tuple[str, int, int]]:
    """Level-2 headings outside code fences; none after ``stop_at``."""
    result = []
    offset = 0
    fence = None
    for line in body.splitlines(keepends=True):
        text = line.rstrip("\r\n")
        if re.match(r"^ {0,3}(`{3,}|~{3,})", text):
            fence = fence_marker(text, fence)
        elif fence is None and re.fullmatch(r"## [^\r\n]+", text):
            result.append((text[3:], offset, offset + len(line)))
            if text[3:] == stop_at:
                break
        offset += len(line)
    return result


def section(
    body: str, name: str, stop_at: str | None = None,
) -> str | None:
    found = headings(body, stop_at)
    matches = [i for i, (heading, _, _) in enumerate(found) if heading == name]
    if not matches:
        return None
    if len(matches) != 1:
        raise MagiSquadError(f"duplicate ## {name} section")
    i = matches[0]
    end = found[i + 1][1] if i + 1 < len(found) else len(body)
    return body[found[i][1]:end].strip()


def section_content(
    body: str, name: str, stop_at: str | None = None,
) -> str:
    value = section(body, name, stop_at)
    if value is None:
        raise MagiSquadError(f"missing ## {name} section")
    return value.partition("\n")[2].strip()


def merge_hold_text(body: str) -> str | None:
    """The text of a review's ``## Merge hold`` section, as ``status``
    reports it; None when the review has no such section or it has no
    text. Two such sections raise."""
    if section(body, "Merge hold", FALLBACK) is None:
        return None
    return section_content(body, "Merge hold", FALLBACK) or None


def merge_requirements(body: str) -> tuple[tuple[str, ...], bool]:
    """The checks that a review requires before the merge, and whether it
    accepts a local CI run (§7.3, #272).

    Only the first lines of ``## Evidence`` count, in the order in which
    ``review post`` writes them. A ``Required before merge:`` line without a
    JSON list, as earlier versions have it, is free text: it names no check,
    and no line after it counts.
    """
    evidence = section(body, "Evidence", FALLBACK) or ""
    lines = [line for line in evidence.split("\n")[1:] if line.strip()]
    names: tuple[str, ...] = ()
    if lines and lines[0].startswith(REQUIRED_CHECKS):
        try:
            value = decode_json(lines[0].removeprefix(REQUIRED_CHECKS))
        except (ValueError, RecursionError):
            value = None
        if not isinstance(value, list) or not all(
            isinstance(name, str) for name in value
        ):
            return (), False
        names = tuple(dict.fromkeys(value))
        del lines[0]
    return names, bool(lines) and lines[0].startswith(
        f"{LOCAL_CI} {LOCAL_CI_ANSWERS[0]}"
    )


def requirement_lines(
    required_checks: list[str], local_ci: str | None,
) -> list[str]:
    """The first lines of ``## Evidence`` that a new review gets."""
    lines = []
    if required_checks:
        if not all(name.strip() for name in required_checks):
            raise MagiSquadError("--required-check needs a check name")
        lines.append(
            f"{REQUIRED_CHECKS} "
            + json.dumps(list(dict.fromkeys(required_checks)))
        )
    if local_ci is not None:
        text = local_ci.rstrip()
        if local_ci.splitlines() != [local_ci] or not text.startswith(
            LOCAL_CI_ANSWERS
        ):
            raise MagiSquadError(
                "--local-ci needs one line that begins with 'accepted, ' or"
                " 'not accepted, ' and gives the reason"
            )
        lines.append(f"{LOCAL_CI} {text}")
    return lines


def refuse_requirement_lines(evidence: str) -> None:
    """Refuse an Evidence text that has a line which only the options of
    ``review post`` write, also as a list item or in emphasis."""
    for line in evidence.splitlines():
        text = re.sub(r"^[\s*+_`-]+", "", line)
        for start, option in (
            (REQUIRED_CHECKS, "--required-check"), (LOCAL_CI, "--local-ci"),
        ):
            if text.startswith(start):
                raise MagiSquadError(
                    f"--evidence file must not have a line that begins with"
                    f" {start!r}; use {option}"
                )


def validate_pr_body(body: str) -> None:
    names = [h[0] for h in headings(body)]
    if names.count("Task") != 1 or names.count("Implementation report") != 1:
        raise MagiSquadError(
            "PR body needs exactly one ## Task and ## Implementation report"
        )
    if names.index("Task") > names.index("Implementation report"):
        raise MagiSquadError("## Task must precede ## Implementation report")


def validate_section(body: str, name: str) -> str:
    if [h[0] for h in headings(body)] != [name] or not body.startswith(
        f"## {name}\n"
    ):
        raise MagiSquadError(
            f"file must contain one complete ## {name} section"
        )
    if not section_content(body, name):
        raise MagiSquadError(f"## {name} must not be empty")
    if name == "Implementation report":
        expected = [
            "Summary",
            "Scope",
            "Files changed",
            "Design decisions",
            "Validation performed",
            "Known limitations",
            "Areas worth extra review",
        ]
        names = re.findall(r"^### (.+)$", body, re.MULTILINE)
        if names != expected:
            raise MagiSquadError(
                "Implementation report must contain the seven prescribed"
                " level-3 fields in order"
            )
    return body.strip()


def pr_footer(body: str) -> re.Match[str] | None:
    """Find pr create's issue reference after the report's content (§7.2).

    The footer is the last ``Closes #<N>`` or ``Ref #<N>`` line in the
    report's section, so a reference line inside the report never wins.
    """
    found = headings(body)
    reports = [h for h in found if h[0] == "Implementation report"]
    if len(reports) != 1:
        return None
    i = found.index(reports[0])
    end = found[i + 1][1] if i + 1 < len(found) else len(body)
    matches = list(FOOTER.finditer(body, found[i][2], end))
    return matches[-1] if matches else None


def closes_issue(body: str) -> bool | None:
    """True for a closing footer, false for a partial one, else None."""
    footer = pr_footer(body)
    return None if footer is None else footer["word"] == "Closes"


def refuse_closing_reference(text: str, issue: int, name: str) -> None:
    """Keep a partial PR from closing its issue through other text."""
    match = re.search(
        rf"\b{CLOSING_KEYWORD}\s*:?\s*#0*{issue}(?![0-9])",
        text,
        re.IGNORECASE,
    )
    if match:
        line = text.count("\n", 0, match.start()) + 1
        raise MagiSquadError(
            f"a partial PR must not close issue #{issue}: the {name} names"
            f' it after a closing keyword on line {line} ("'
            + " ".join(match[0].split())
            + '"); reword it so the issue stays open'
        )


def refuse_partial_closing(body: str, text: str, name: str) -> None:
    """Apply the closing-keyword refusal while the body's footer is Ref."""
    footer = pr_footer(body)
    if footer is not None and footer["word"] == "Ref":
        refuse_closing_reference(text, int(footer["issue"]), name)


def replace_section(body: str, name: str, replacement: str) -> str:
    validate_pr_body(body)
    replacement = validate_section(replacement, name)
    found = headings(body)
    i = next(i for i, h in enumerate(found) if h[0] == name)
    start = found[i][1]
    end = found[i + 1][1] if i + 1 < len(found) else len(body)
    # pr create's footer follows the report, outside its content; it is
    # kept as written, whether it closes the issue or not.
    if name == "Implementation report":
        footer = pr_footer(body)
        if footer:
            end = footer.start()
    return body[:start] + replacement + "\n\n" + body[end:]


def require_open_issue(issue: dict) -> None:
    """Refuse a pull request or a closed issue as the issue a PR closes."""
    if issue["is_pull_request"]:
        raise MagiSquadError("Task requires an issue, not a pull request")
    if issue["state"] != "open":
        raise MagiSquadError("Task requires an open issue")


def task_from_issue(issue: dict) -> str:
    """Copy issue wording into one Task section, nesting only ATX headings."""
    require_open_issue(issue)
    body = issue["body"].replace("\r\n", "\n").replace("\r", "\n")
    if not body.strip():
        raise MagiSquadError("issue body must not be empty")
    lines = []
    fence = None
    for line in body.splitlines(keepends=True):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})([^\n]*)", line)
        if fence is not None:
            if (marker and marker[1][0] == fence[0]
                    and len(marker[1]) >= len(fence)
                    and not marker[2].strip()):
                fence = None
        elif marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
        else:
            heading = re.match(r"^( {0,3})(#{1,6})(?=[ \t\n]|$)", line)
            if heading:
                level = min(max(len(heading[2]) + 1, 3), 6)
                line = heading[1] + "#" * level + line[heading.end():]
        lines.append(line)
    if fence is not None:
        # The issue ends the code block implicitly; the appended report cannot.
        lines.append(("" if lines[-1].endswith("\n") else "\n") + fence + "\n")
    title = issue["title"].replace("\r\n", "\n").replace("\r", "\n")
    sentence = COPY_SENTENCE.format(number=issue["number"], title=title)
    task = f"## Task\n\n{sentence}\n\n" + "".join(lines)
    validate_section(task, "Task")
    return task


def copied_task(task: str) -> bool:
    """Report whether a Task section is pr create's copy of its issue."""
    paragraph = section_content(task, "Task").split("\n\n", 1)[0]
    return COPY_PATTERN.fullmatch(paragraph) is not None


def merge_directive(body: str) -> str | None:
    """Recognize the exact opening line of decision prose, not its tag."""
    return {
        MERGE_INSTRUCTION: "record",
        MERGE_WITHDRAWAL: "withdraw",
    }.get(first_line(body))


def opens_with(body: str, text: str) -> bool:
    """Match an opening line, ignoring leading emphasis or code markers."""
    return first_line(body).lstrip(" \t*_`").startswith(text)


def render_record(kind: str, recommendation: str) -> str:
    line = f"{DECISION_RECORD}: kind={kind} recommendation={recommendation}"
    if RECORD_LINE.fullmatch(line) is None:
        raise MagiSquadError("invalid decision record line")
    return line


def record_conflict(
    kind: str, finding: str, budget: int | None, task: str | None,
) -> str | None:
    """Name what contradicts a kind in the decision itself.

    ``decision post`` refuses these combinations of its options, and
    ``status`` reports a hand-written record line naming one as ``unknown``.
    """
    if (kind == "finding") != (finding != "none"):
        return (
            f"a decision on {finding} is kind finding, not {kind}"
            if finding != "none"
            else "kind finding requires a specific finding"
        )
    if (kind == "task-amendment") != (task is not None):
        return (
            f"a Task amendment is kind task-amendment, not {kind}"
            if task is not None
            else "kind task-amendment requires the amended Task (--task)"
        )
    if kind in ("budget", "closing-pass") and budget is None:
        return f"kind {kind} requires budget= (--budget)"
    if kind in RECORD_KINDS and budget is not None:
        return f"kind {kind} is a record and carries no budget= (--budget)"
    return None


def decision_record(
    prose: str, finding: str, budget: int | None, task: str | None,
) -> tuple[str, str | None, str | None]:
    """Read kind and recommendation from the prose after the header.

    Returns the kind, the recommendation, and the reason a line that opens
    with ``Decision record`` was not accepted. A standing instruction or
    withdrawal is kind ``merge-instruction`` without a recommendation; any
    other decision without an accepted line is ``unknown`` (§7.9).
    """
    if merge_directive(prose):
        return "merge-instruction", None, None
    if not opens_with(prose, DECISION_RECORD):
        return "unknown", "unknown", None
    line = first_line(prose)
    match = RECORD_LINE.fullmatch(line)
    problem = (
        record_conflict(match["kind"], finding, budget, task) if match
        else f"malformed decision record line: {line}"
    )
    if problem:
        return "unknown", "unknown", problem
    if match["kind"] == "ci-exception":
        try:
            read_ci_exception(prose)
        except MagiSquadError as error:
            return "unknown", "unknown", str(error)
    if match["kind"] == "final-run":
        try:
            read_second_line(prose, FINAL_RUN_PERMISSION, "head")
        except MagiSquadError as error:
            return "unknown", "unknown", str(error)
    return match["kind"], match["recommendation"], None


def read_final_run_script(body: str) -> str:
    """The script that a ``FINAL_RUN`` comment names (§7.1, #273): in ASCII,
    after exactly one blank line, and a path that §9 allows."""
    blank, _, rest = body.partition("\n")[2].partition("\n")
    if blank or not rest.startswith(FINAL_RUN):
        raise MagiSquadError(
            f"one blank line and then the line {FINAL_RUN.rstrip(': ')!r}"
            " must follow the first line")
    if not first_line(rest).isascii():
        raise MagiSquadError(
            f"the line {FINAL_RUN.rstrip(': ')!r} is not in ASCII")
    return validate_script(
        read_second_line(body, FINAL_RUN, "script"), "script")


def read_second_line(body: str, start: str, field: str) -> str:
    """The value of the JSON object with the one string ``field`` that
    follows ``start`` in the next line of ``body`` that has text (#273)."""
    line = first_line(body.partition("\n")[2].lstrip("\r\n"))
    try:
        if not line.startswith(start):
            raise MagiSquadError("it does not follow the first line")
        value = decode_json(line.removeprefix(start))
        if not isinstance(value, dict) or set(value) != {field} or (
                not isinstance(value[field], str)):
            raise MagiSquadError(f"it needs exactly the string {field}")
        if field == "head" and re.fullmatch(SHA, value[field]) is None:
            raise MagiSquadError("head is no full commit SHA")
        return value[field]
    except (MagiSquadError, ValueError, RecursionError) as error:
        raise MagiSquadError(
            f"malformed line {start.rstrip(': ')!r}: {error}") from None


def ci_entry(value: object) -> dict:
    """One CI entry of ``merge_blockers``, without its message and flag."""
    kind = value.get("kind") if isinstance(value, dict) else None
    fields = (
        CI_ENTRY_FIELDS.get(kind) if isinstance(kind, str) else None
    )
    if fields is None or any(name not in value for name in fields):
        raise MagiSquadError(
            "a CI entry is an entry of merge_blockers with the kind "
            + ", ".join(CI_ENTRY_FIELDS) + " and that kind's fields"
        )
    # A field that the entry would lose could be a limit that somebody set.
    extra = {"name", "result", "id"} & set(value) - set(fields)
    if extra:
        raise MagiSquadError(
            f"a CI entry of kind {kind} has no {' or '.join(sorted(extra))}"
        )
    results = {
        "ci_check": ("failed", "pending"), "final_run": ("failed", None),
    }.get(kind, ("skipped", None))
    if (
        "name" in fields and not isinstance(value["name"], str)
        or "result" in fields and value["result"] not in results
        or "id" in fields and type(value["id"]) is not int
    ):
        raise MagiSquadError(f"invalid field in a CI entry of kind {kind}")
    return {"kind": kind, **{name: value[name] for name in fields}}


def ci_entries(value: object) -> list[dict]:
    if not isinstance(value, list) or not value:
        raise MagiSquadError(
            "a CI exception needs a JSON list with at least one CI entry"
        )
    return [ci_entry(entry) for entry in value]


def count_entries(entries: list[dict]) -> Counter[tuple]:
    """How often each CI entry occurs: two checks can have one name."""
    return Counter(
        (e["kind"], *(e[name] for name in CI_ENTRY_FIELDS[e["kind"]]))
        for e in entries
    )


def render_ci_exception(head: str, entries: list[dict]) -> str:
    return CI_EXCEPTION + json.dumps({"head": head, "blockers": entries})


def read_ci_exception(prose: str) -> dict:
    """The head and the CI entries of a ``ci-exception``, from its decision
    record line on (§7.6, #272)."""
    line = first_line(prose.partition("\n")[2].lstrip("\r\n"))
    try:
        if not line.startswith(CI_EXCEPTION):
            raise MagiSquadError("it does not follow the decision record")
        value = decode_json(line.removeprefix(CI_EXCEPTION))
        if not isinstance(value, dict) or set(value) != {"head", "blockers"}:
            raise MagiSquadError("it needs exactly head and blockers")
        head = value["head"]
        if not isinstance(head, str) or re.fullmatch(SHA, head) is None:
            raise MagiSquadError("head is no full commit SHA")
        return {"head": head, "blockers": ci_entries(value["blockers"])}
    except (MagiSquadError, ValueError, RecursionError) as error:
        raise MagiSquadError(f"malformed CI exception line: {error}") from None


def validate_merge_directive(
    body: str, finding: str, budget: int | None, task: str | None,
) -> str | None:
    directive = merge_directive(body)
    if directive and (
        finding != "none" or budget is not None or task is not None
        or re.search(r"\bbudget=", body)
    ):
        raise MagiSquadError(
            "standing merge decisions must be general decisions without"
            " a Task amendment or budget="
        )
    return directive


def review_findings(body: str) -> list[dict[str, str]]:
    content = section_content(body, "Findings", FALLBACK)
    if content == "none":
        return []
    result = []
    seen = set()
    for line in content.splitlines():
        match = LIST_PATTERN.fullmatch(line)
        if not match or not match["title"].strip() or match["finding"] in seen:
            raise MagiSquadError("invalid or duplicate ## Findings entry")
        seen.add(match["finding"])
        result.append(match.groupdict())
    if not result:
        raise MagiSquadError("## Findings must list findings or say none")
    return result


def validate_review_body(body: str) -> list[dict[str, str]]:
    names = [h[0] for h in headings(body, FALLBACK)]
    allowed = [
        "Summary",
        "Verified dispositions",
        "Findings",
        "Merge hold",
        "Standards",
        "Spec",
        "Evidence",
        "Unanchored findings",
    ]
    if names[:3] != allowed[:3] or len(names) != len(set(names)):
        raise MagiSquadError(
            "review requires Summary, Verified dispositions, Findings in order"
        )
    if any(n not in allowed for n in names) or names != sorted(
        names, key=allowed.index
    ):
        raise MagiSquadError("review sections are unknown or out of order")
    for name in allowed[:2]:
        if not section_content(body, name, FALLBACK):
            raise MagiSquadError(f"## {name} must not be empty")
    if "Merge hold" in names and not section_content(
        body, "Merge hold", FALLBACK
    ):
        raise MagiSquadError("## Merge hold must not be empty")
    return review_findings(body)


def is_deferred(severity: str, text: str | None) -> bool:
    """Whether a finding's text marks it deferred by a closing pass (#197).

    ``text`` is the finding's usable root comment or, while it has none, its
    ``## Unanchored findings`` entry. The first non-empty line after the
    finding line must be exactly the fixed line; a blocking finding is never
    deferred.
    """
    if severity != "optional" or not text:
        return False
    # Lines end at LF, as first_line() ends the finding line; a CR before
    # it is a line end too.
    rest = [
        line.removesuffix("\r") for line in text.split("\n")[1:]
        if line.strip()
    ]
    return bool(rest) and rest[0] == DEFERRED_LINE


def entry_marker(key: int | str) -> re.Pattern[str]:
    """A marker line of an ``## Unanchored findings`` section written
    with ``key``: an entry's first line or the section's last (#197)."""
    return re.compile(
        r"^<!-- agent-squad (?:entry=(REV-[1-9][0-9]*)|end)"
        rf" key={key} -->\r*$",
        re.MULTILINE,
    )


def unanchored_section(roots: list[tuple[str, str]]) -> str:
    """The ``## Unanchored findings`` section holding each root's text.

    A marker line opens each entry and another ends the section. The
    markers carry the lowest key that no line of any root text matches, so
    the entries' bounds do not depend on their text (#197). Without roots
    the section is empty, as before.
    """
    if not roots:
        return f"## {FALLBACK}\n\n"
    key = 1
    while any(entry_marker(key).search(text) for _, text in roots):
        key += 1
    return (
        f"## {FALLBACK}\n\n"
        + "".join(
            f"<!-- agent-squad entry={fid} key={key} -->\n{text}\n\n"
            for fid, text in roots
        )
        + f"<!-- agent-squad end key={key} -->"
    )


FIRST_MARKER = re.compile(
    r"<!-- agent-squad entry=REV-[1-9][0-9]* key=([1-9][0-9]*)"
    r" -->\r*(?:\n|$)"
)


def unanchored_text(body: str) -> dict[str, str]:
    """Each finding's ``## Unanchored findings`` entry.

    A section whose first line is an entry marker is read by its markers:
    an entry is the text between its marker and the next one with the same
    key (#197). A section without markers, which releases before 0.10.0
    wrote, is read as they read it: every finding line starts an entry.
    """
    value = section(body, FALLBACK, FALLBACK)
    if value is None:
        return {}
    content = value.partition("\n")[2].lstrip()
    first = FIRST_MARKER.match(content)
    if first is None:
        result = {}
        current = None
        for line in content.splitlines():
            match = PATTERNS["finding"].fullmatch(line)
            if match:
                current = match["finding"]
                if current in result:
                    raise MagiSquadError(
                        "duplicate Unanchored findings entry"
                    )
                result[current] = line + "\n"
            elif current is not None:
                result[current] += line + "\n"
        return {k: v.strip() for k, v in result.items()}
    listed = {f["finding"] for f in review_findings(body)}
    marks = list(entry_marker(first[1]).finditer(content))
    if marks[-1][1] is not None or content[marks[-1].end():].strip():
        raise MagiSquadError(
            "Unanchored findings must end with their end marker"
        )
    result = {}
    for mark, following in zip(marks, marks[1:]):
        fid = mark[1]
        if fid is None or fid not in listed:
            raise MagiSquadError(
                "Unanchored findings entry of no listed finding"
            )
        if fid in result:
            raise MagiSquadError("duplicate Unanchored findings entry")
        result[fid] = content[mark.end():following.start()].strip()
    return result


def allocate_id(snapshot: Snapshot) -> int:
    """Reserve IDs across authors and resolved threads."""
    maximum = 0
    for comment in snapshot.comments:
        if comment.in_reply_to_id is None:
            match = PATTERNS["finding"].fullmatch(
                first_line(comment.evidence.body)
            )
            if match:
                maximum = max(maximum, int(match["finding"][4:]))
    for review in snapshot.reviews:
        try:
            line = parse_line(first_line(review.evidence.body))
            if line is None or line.kind != "review":
                continue
            for name in ("Findings", "Unanchored findings"):
                value = section(
                    review.evidence.body, name, FALLBACK
                ) or ""
                content = value.partition("\n")[2].lstrip()
                first = FIRST_MARKER.match(content)
                if name != "Findings" and first is not None:
                    # A marked section names its findings in its markers;
                    # a finding line quoted in an entry is text (#197).
                    found = [
                        mark[1] for mark in
                        entry_marker(first[1]).finditer(content)
                        if mark[1] is not None
                    ]
                else:
                    found = [
                        match["finding"] for text in value.splitlines()
                        if (match := (
                            LIST_PATTERN
                            if name == "Findings"
                            else PATTERNS["finding"]
                        ).fullmatch(text))
                    ]
                for fid in found:
                    maximum = max(maximum, int(fid[4:]))
        except MagiSquadError:
            continue
    return maximum + 1


def order(evidence: Evidence | dict) -> tuple[datetime, int]:
    if isinstance(evidence, Evidence):
        return (
            datetime.fromisoformat(evidence.created_at.replace("Z", "+00:00")),
            evidence.id,
        )
    return (
        datetime.fromisoformat(evidence["created_at"].replace("Z", "+00:00")),
        evidence["id"],
    )


def newer(a: Evidence | dict | None, b: Evidence | dict | None) -> bool:
    return a is not None and (b is None or order(a) > order(b))


def cited_decision_problem(
    decisions: list[dict], reviews: list[dict], finding: dict,
    cited: int | str,
) -> str | None:
    """Why ``DISPOSITION decided <cited>`` may not answer ``finding``.

    ``decisions`` and ``reviews`` are those ``derive`` accepted, so a comment
    that is no decision, has a malformed header, or was posted by an account
    without authority is not among them. A decision qualifies when it is
    newer than the review that raised the finding and either names the
    finding or is a Task amendment (§7.5, #225).
    """
    fid = finding["finding"]
    decision = next(
        (d for d in decisions if str(d["id"]) == str(cited)), None
    )
    if decision is None:
        return f"{cited} names no valid DECISION comment on this PR"
    if decision["finding"] == "none":
        if decision["task"] is None:
            return (
                f"decision {cited} is a general decision that is not a Task"
                f" amendment; cite a decision on {fid}"
            )
    elif decision["finding"] != fid:
        return f'decision {cited} is on {decision["finding"]}, not {fid}'
    opening = next(r for r in reviews if r["id"] == finding["opening_review"])
    if not newer(decision, opening):
        return (
            f"decision {cited} is not newer than the review that raised {fid}"
        )
    return None


def evidence_dict(evidence: Evidence) -> dict:
    return asdict(evidence)


def with_submitted(snapshot: Snapshot, drafts: tuple[int, ...]) -> Snapshot:
    """The read as it will be once the pending reviews ``drafts`` are
    submitted as comments, in that order (§11.1, #187).

    Each draft takes the ``commented`` state and a time after every record
    in the read, one second after the previous draft, as a submission at
    that moment would; every other record stays as read. ``derive`` then
    counts a draft as it will count the submitted review.
    """
    if not drafts:
        return snapshot
    latest = max(
        order(e)[0] for e in (
            *(r.evidence for r in snapshot.reviews),
            *(c.evidence for c in snapshot.comments),
            *snapshot.conversation,
        )
    )
    times = {
        draft: (latest + timedelta(seconds=step)).isoformat()
        for step, draft in enumerate(drafts, start=1)
    }
    return replace(snapshot, reviews=tuple(
        replace(
            review, state=ReviewState.COMMENTED, display_state=None,
            evidence=replace(
                review.evidence, created_at=times[review.evidence.id],
            ),
        )
        if review.evidence.id in times else review
        for review in snapshot.reviews
    ))


def approved_review_head(
    snapshot: Snapshot, config: Configuration,
) -> str | None:
    """The head that the latest valid tagged approving review names.

    The reviews are the ones derive() accepts, by its own checks and in its
    own order, so an approval that ``status`` rejects is not reported: one
    that lists a blocking finding, or follows a blocking finding that no
    verification had settled when it was posted, among the rest. Only two
    things differ. derive()'s Git ancestry checks are answered as passing,
    so no Git object is read or fetched, and the snapshot may hold no PR
    conversation, which decides nothing about a review. An approval counts
    only in the forge's approved state (§7.3). pr cleanup reports this for
    information after the forge merged (#175).
    """
    state = derive(
        snapshot, config, (), snapshot.pr.base,
        lambda commit, descendant: True, base_tip=snapshot.pr.base,
    )
    approving = {
        review.evidence.id for review in snapshot.reviews
        if review.state == requested_state("approved")
    }
    return next(
        (
            review["head"] for review in reversed(state["reviews"])
            if review["verdict"] == "approved" and review["id"] in approving
        ),
        None,
    )


def derive(
    snapshot: Snapshot,
    config: Configuration,
    worktrees: tuple[Worktree, ...],
    base: str,
    ancestor: Callable[[str, str], bool],
    *,
    base_tip: str,
    dirty: bool = False,
    reviewer_live: bool = False,
    updates: (
        Callable[[str], tuple[list[dict[str, str]], str | None]] | None
    ) = None,
    run_reason: Callable[[str, str, list[str]], str | None] | None = None,
) -> dict:
    """Reconstruct all §7.9 facts without reading or writing protocol files.

    ``updates`` finds the base updates from a reviewed commit to the head, or
    why there are none (§7.10, #250). Without it, an approval counts only at
    the commit that was reviewed. ``run_reason`` says why the reviewed commit
    needs a final run, given its base and the commits with a pass, the latest
    first (§7.9, #273). Without it, every reviewed commit needs one.
    """
    pr = snapshot.pr
    diagnostics = []
    implementer = config.implementer.forge_account.casefold()
    reviewer = config.reviewer.forge_account.casefold()
    developers = {a.casefold() for a in config.developer_accounts} | {
        implementer
    }

    def diagnostic(
        kind: str, evidence: Evidence, detail: str, repair: str | None = None
    ) -> None:
        diagnostics.append(
            {
                "kind": kind,
                "id": evidence.id,
                "detail": detail,
                "repair": repair,
            }
        )

    def tagged(e: Evidence, kinds: set[str]) -> TaggedLine | None:
        try:
            parsed = parse_line(first_line(e.body))
        except MagiSquadError as error:
            diagnostic("malformed", e, str(error))
            return None
        # A NOTE carries no authority anywhere, whoever posts it (§7.1).
        if parsed is None or parsed.kind == "note":
            return None
        authors = {
            "review": {reviewer},
            "finding": {reviewer, implementer},
            "disposition": {implementer},
            "verification": {reviewer},
            "decision": developers,
            "stop": {reviewer, implementer},
            # The Implementer identity alone, whatever developer_accounts
            # says: each line reports what its command did (#236, #241).
            "local_ci": {implementer},
            "final_run": {implementer},
            "extension": {implementer},
        }
        if (
            parsed.kind not in kinds
            or e.author.casefold() not in authors[parsed.kind]
        ):
            diagnostic(
                "unauthorized",
                e,
                f"{parsed.kind} is not valid here for {e.author}",
            )
            return None
        return parsed

    decisions = []
    stops = []
    extensions = []
    local_result = None
    ci_exception = None
    runs = []
    for comment in sorted(snapshot.conversation, key=order):
        parsed = tagged(
            comment,
            {"decision", "stop", "local_ci", "final_run", "extension"},
        )
        if parsed and parsed.kind == "local_ci":
            # No gate, next action, approval condition, or budget reads it
            # (§7.9, #236); merge_blockers does (§7.10, #272).
            if parsed.fields["head"] == pr.head:
                local_result = {
                    "id": comment.id,
                    "created_at": comment.created_at,
                    "result": parsed.fields["result"],
                }
        elif parsed and parsed.kind == "final_run":
            # Like a local CI result, only merge_blockers reads it (#273).
            try:
                # Git would read a short ID as the commit that it begins.
                if len(parsed.fields["head"]) != len(pr.head):
                    raise MagiSquadError(
                        "head is no full commit ID of this repository")
                script = read_final_run_script(comment.body)
            except MagiSquadError as error:
                diagnostic("malformed", comment, str(error))
                continue
            runs.append({
                "id": comment.id, "created_at": comment.created_at,
                "script": script, **parsed.fields,
            })
        elif parsed and parsed.kind == "extension":
            # No decision: it lifts no stop, settles no question, and leaves
            # a standing merge instruction and a closing pass alone (#241).
            extensions.append({
                **evidence_dict(comment),
                "budget": int(parsed.fields["budget"]),
            })
        elif parsed:
            entry = {**evidence_dict(comment), **parsed.fields}
            if parsed.kind == "decision":
                if "budget" in entry:
                    entry["budget"] = int(entry["budget"])
                try:
                    task = section(comment.body, "Task")
                    if task is not None:
                        if entry["finding"] != "none":
                            raise MagiSquadError(
                                "a Task amendment must be a general decision"
                            )
                        validate_section(task + "\n", "Task")
                    entry["task"] = task
                    prose = comment.body.partition("\n")[2].lstrip("\r\n")
                    entry["merge_directive"] = validate_merge_directive(
                        prose, entry["finding"], entry.get("budget"), task,
                    )
                except MagiSquadError as error:
                    diagnostic("malformed", comment, str(error))
                    continue
                # A rejected record line leaves the decision in force as an
                # ordinary one, as every decision without the line is.
                entry["kind"], entry["recommendation"], problem = (
                    decision_record(
                        prose, entry["finding"], entry.get("budget"), task
                    )
                )
                if problem:
                    diagnostic("malformed_decision_record", comment, problem)
                elif entry["kind"] == "ci-exception":
                    # Only the latest one for the current head counts.
                    exception = read_ci_exception(prose)
                    if exception["head"] == pr.head:
                        ci_exception = {
                            "id": comment.id, "author": comment.author,
                            "created_at": comment.created_at, **exception,
                        }
                decisions.append(entry)
            else:
                stops.append(entry)

    parsed_roots: dict[str, list[tuple[Comment, TaggedLine]]] = {}
    parsed_replies: dict[int, list[tuple[Evidence, TaggedLine]]] = {}
    for comment in sorted(snapshot.comments, key=lambda c: order(c.evidence)):
        root = comment.in_reply_to_id is None
        parsed = tagged(
            comment.evidence,
            {"finding"} if root else {"disposition", "verification"},
        )
        if parsed:
            if root:
                parsed_roots.setdefault(parsed.fields["finding"], []).append(
                    (comment, parsed)
                )
            else:
                parsed_replies.setdefault(comment.in_reply_to_id, []).append(
                    (comment.evidence, parsed)
                )
    resolution = {t.root_id: t for t in snapshot.threads}
    reviews = []
    latest_review = None
    findings = []
    seen_ids = set()

    def thread_state(finding: dict, until: Evidence | None = None) -> dict:
        root = finding["root"]
        disposition = None
        verification = None
        for e, parsed in parsed_replies.get(root["id"] if root else -1, []):
            if until is not None and newer(e, until):
                continue
            entry = {**evidence_dict(e), **parsed.fields}
            if parsed.kind == "disposition":
                entry["value"] = next(
                    value for value in DISPOSITIONS
                    if value.replace("-", "_") in parsed.fields
                )
                if entry["value"] == "fixed" and (
                    not ancestor(entry["sha"], pr.head)
                    or ancestor(entry["sha"], finding["opening_head"])
                ):
                    if until is None:
                        diagnostic(
                            "invalid_disposition",
                            e,
                            "fixed SHA must be reachable from current head and"
                            " absent from opening head",
                        )
                    continue
                if entry["value"] == "decided":
                    problem = cited_decision_problem(
                        decisions, reviews, finding, entry["decision"]
                    )
                    if problem:
                        if until is None:
                            diagnostic("invalid_disposition", e, problem)
                        continue
                    entry["decision"] = int(entry["decision"])
                disposition = entry
            else:
                entry["value"] = parsed.fields["verification"]
                verification = entry
        decision = next(
            (
                d
                for d in reversed(decisions)
                if d["finding"] == finding["finding"]
                and (until is None or not newer(d, until))
            ),
            None,
        )
        settled = bool(verification and verification["value"] != "NOT FIXED")
        return {
            "latest_disposition": disposition,
            "latest_verification": verification,
            "latest_decision": decision,
            "settled": settled,
        }

    for review in sorted(snapshot.reviews, key=lambda r: order(r.evidence)):
        e = review.evidence
        parsed = tagged(e, {"review"})
        if parsed is None:
            continue
        fields = parsed.fields
        try:
            listed = validate_review_body(e.body)
            if (
                int(fields["pr"]) != pr.number
                or fields["head"] != review.commit_id
                or review.state == ReviewState.PENDING
                or not ancestor(fields["base"], fields["head"])
                or not ancestor(fields["base"], base_tip)
            ):
                raise MagiSquadError(
                    "review target, commit, base ancestry, or submission is"
                    " invalid"
                )
            if any(f["finding"] in seen_ids for f in listed):
                raise MagiSquadError(
                    "finding ID is listed by more than one tagged review"
                )
            verdict = fields["verdict"]
            if verdict == "approved" and (
                any(f["severity"] == "blocking" for f in listed)
                or any(
                    f["severity"] == "blocking"
                    and not thread_state(f, e)["settled"]
                    for f in findings
                )
            ):
                raise MagiSquadError(
                    "approved review has unsettled blocking findings"
                )
            prior = reviews[-1] if reviews else None
            not_fixed = any(
                p.fields.get("verification") == "NOT FIXED"
                and not newer(reply, e)
                and newer(reply, prior)
                for entries in parsed_replies.values()
                for reply, p in entries
            )
            if (
                verdict == "changes_requested"
                and not any(f["severity"] == "blocking" for f in listed)
                and not not_fixed
            ):
                raise MagiSquadError(
                    "changes_requested has no blocking finding or NOT FIXED in"
                    " this pass"
                )
            fallback = unanchored_text(e.body)
        except MagiSquadError as error:
            diagnostic("malformed_review", e, str(error))
            continue
        entry = {
            **evidence_dict(e),
            **fields,
            "pr": pr.number,
            "commit_id": review.commit_id,
            "state": review.state_label,
            "current": review.commit_id == pr.head,
            "findings": listed,
        }
        reviews.append(entry)
        latest_review = review
        # A dismissal is not a state (§7.3, §11.0): Forgejo dismisses a
        # reviewer's earlier decisions when the reviewer submits a new one.
        if review.state != requested_state(fields["verdict"]):
            diagnostic(
                "forge_state_mismatch",
                e,
                f'{review.state_label} does not mirror {fields["verdict"]}',
            )
        incomplete = False
        for listed_finding in listed:
            fid = listed_finding["finding"]
            seen_ids.add(fid)
            candidates = parsed_roots.get(fid, [])
            eligible = []
            for candidate, line in candidates:
                if (
                    not candidate.path or candidate.line is None
                    or candidate.side != "RIGHT"
                ):
                    continue
                if (
                    line.fields["severity"] != listed_finding["severity"]
                    or line.fields["title"] != listed_finding["title"]
                ):
                    diagnostic(
                        "malformed_finding",
                        candidate.evidence,
                        "root differs from its review Findings list",
                    )
                    continue
                if (
                    candidate.evidence.author.casefold() == implementer
                    and implementer != reviewer
                    and candidate.evidence.body.strip() != fallback.get(fid)
                ):
                    diagnostic(
                        "unauthorized",
                        candidate.evidence,
                        "Implementer roots must copy the Unanchored findings"
                        " entry",
                    )
                    continue
                eligible.append((candidate, line))
            if len(eligible) > 1:
                diagnostic(
                    "duplicate_finding", e, f"{fid} has multiple root comments"
                )
                eligible = []
            comment, line = eligible[0] if eligible else (None, None)
            root = evidence_dict(comment.evidence) if comment else None
            resolution_state = (
                resolution.get(comment.evidence.id) if comment else None
            )
            text = fallback.get(fid)
            if line is None and text:
                line = parse_line(first_line(text))
            deferred = is_deferred(
                listed_finding["severity"],
                comment.evidence.body if comment else text,
            )
            replies = [
                evidence_dict(c.evidence)
                for c in snapshot.comments
                if comment and c.in_reply_to_id == comment.evidence.id
            ]
            finding = {
                **listed_finding,
                "category": line.fields["category"] if line else None,
                "opening_review": e.id,
                "opening_head": fields["head"],
                "opening_base": fields["base"],
                "root": root,
                "replies": sorted(replies, key=order),
                "unanchored_body": text,
                "anchor": (
                    {
                        "path": comment.path,
                        "line": comment.line,
                        "start_line": comment.start_line,
                        "side": comment.side,
                    }
                    if comment
                    else None
                ),
                "node_id": (
                    resolution_state.node_id if resolution_state else None
                ),
                "resolved": (
                    (resolution_state.resolved if resolution_state else False)
                    if snapshot.can_read_thread_resolution else None
                ),
                "unanchored": comment is None,
                "deferred": deferred,
            }
            findings.append(finding)
            if comment is None:
                incomplete = True
                if finding["severity"] == "optional":
                    diagnostic(
                        "optional_unanchored",
                        e,
                        f"{fid} has no root; advisory only",
                        "magi-squad thread open --as reviewer --pr"
                        f" {pr.number} --finding {fid} --path <path> --line"
                        " <line>",
                    )
        if incomplete:
            repair = (
                f"magi-squad review post --as reviewer --pr {pr.number}"
                f' --resume {e.id} --head {fields["head"]} --base'
                f' {fields["base"]} --verdict {fields["verdict"]} --summary'
                " <file> --verified-dispositions <file> [--merge-hold <file>]"
                " [--standards <file>] [--spec <file>] [--evidence <file>]"
                " [--required-check <name>]... [--local-ci <text>]"
                " --threads <file>"
                if entry["current"]
                else (
                    "magi-squad thread open --as implementer --pr"
                    f" {pr.number} --finding <REV-n> --path <path> --line"
                    " <line>"
                )
            )
            diagnostic(
                "incomplete_review",
                e,
                "review has a listed finding without a root",
                repair,
            )
    for finding in findings:
        finding.update(thread_state(finding))

    latest = reviews[-1] if reviews else None
    # Standing instructions, Task approvals, hold releases, and CI
    # exceptions are records: they lift no stop, settle no question, and are
    # no design decision.
    ordinary_decisions = [
        d for d in decisions
        if not d["merge_directive"] and d["kind"] not in RECORD_KINDS
    ]
    latest_decision = ordinary_decisions[-1] if ordinary_decisions else None
    # Only an ordinary general decision lifts a stop: a decision on one
    # finding settles its thread and lifts none (#214).
    general_decisions = [
        d for d in ordinary_decisions if d["finding"] == "none"
    ]
    latest_general = general_decisions[-1] if general_decisions else None
    latest_stop = stops[-1] if stops else None
    amendments = [d for d in decisions if d.get("task")]
    amendment = amendments[-1] if amendments else None
    directives = [d for d in decisions if d["merge_directive"]]
    instruction = directives[-1] if directives else None
    merge_instruction = (
        {k: instruction[k] for k in ("id", "author", "created_at")}
        if instruction and instruction["merge_directive"] == "record"
        and newer(instruction, latest_stop) and newer(instruction, amendment)
        else None
    )
    # A closing pass lasts until a newer stop or Task amendment, the events
    # that also cancel a standing merge instruction (#197). It is reported
    # only: no gate, next action, or approval condition reads it.
    closings = [d for d in decisions if d["kind"] == "closing-pass"]
    closing = closings[-1] if closings else None
    closing_pass = (
        {k: closing[k] for k in ("id", "author", "created_at")}
        if closing and newer(closing, latest_stop)
        and newer(closing, amendment)
        else None
    )
    hold_text = merge_hold_text(latest["body"]) if latest else None
    # Only a release newer than the review that carries the hold counts, so a
    # later held review needs its own (§7.10).
    releases = [
        d for d in decisions
        if d["kind"] == "hold-release" and newer(d, latest)
    ]
    release = (
        {k: releases[-1][k] for k in ("id", "author", "created_at")}
        if releases else None
    )
    merge_hold = (
        {"review_id": latest["id"], "text": hold_text,
         "released": release is not None, "release": release}
        if hold_text else None
    )
    try:
        validate_pr_body(pr.evidence.body)
        task = section(pr.evidence.body, "Task")
        report = section(pr.evidence.body, "Implementation report")
    except MagiSquadError as error:
        diagnostic("malformed_pr_body", pr.evidence, str(error))
        task = report = None
    effective_task = amendment["task"] if amendment else task
    task_stale = task != effective_task
    if task_stale:
        # The repair re-runs the amendment's own command, so it repeats the
        # amendment's recommendation; one posted before #147 has none.
        recommendation = amendment["recommendation"]
        if recommendation not in RECOMMENDATIONS:
            recommendation = "<" + "|".join(RECOMMENDATIONS) + ">"
        diagnostic(
            "task_body_stale",
            pr.evidence,
            "PR Task differs from the latest amendment",
            f"magi-squad decision post --as implementer --pr {pr.number}"
            " --finding none --kind task-amendment"
            f" --recommendation {recommendation}"
            " --task <same-task-file> --body <decision-file>",
        )
    used = len(reviews)
    budget_decisions = [d for d in decisions if "budget" in d]
    budgets = sorted([*budget_decisions, *extensions], key=order)
    effective = budgets[-1]["budget"] if budgets else config.max_review_passes
    # A budget that the Developer set is a limit: no automatic extension
    # follows it (§7.8, #241).
    extension_available = (
        not budget_decisions
        and len(extensions) < config.automatic_extensions
    )
    implementation = next(
        (w for w in worktrees if w.branch == f"refs/heads/{pr.head_branch}"),
        None,
    )
    unsettled = [f for f in findings if not f["settled"]]
    blocking = [f for f in unsettled if f["severity"] == "blocking"]
    needs_decision = bool(
        latest
        and latest["verdict"] == "needs_human"
        and not newer(latest_decision, latest)
    )
    needs_decision |= any(
        f["latest_disposition"]
        and f["latest_disposition"]["value"] == "needs-human"
        and not newer(f["latest_decision"], f["latest_disposition"])
        for f in unsettled
    )
    unaddressed = [
        f["finding"] for f in unsettled
        if not f["unanchored"]
        and not newer(f["latest_disposition"], f["latest_verification"])
    ]
    same_head = bool(
        latest
        and latest["head"] == pr.head
        and blocking
        and not all(
            f["latest_disposition"]
            and f["latest_disposition"]["value"] in NO_FIX_DISPOSITIONS
            for f in blocking
        )
    )
    gates = {
        "stopped": newer(latest_stop, latest_general),
        "needs_decision": bool(needs_decision),
        "unanchored_findings": any(f["unanchored"] for f in blocking),
        "unaddressed_findings": bool(unaddressed),
        "same_head_requires_no_fix": same_head,
        "task_amended": newer(amendment, latest),
        "budget_exhausted": used >= effective,
        "not_pushed": (
            implementation is None or implementation.head != pr.head or dirty
        ),
        "reviewer_live": reviewer_live,
    }
    approving_state = (
        latest_review is not None
        and latest_review.state == requested_state("approved")
    )
    state_reason = (
        "latest review was dismissed on the forge" if approving_state
        else f"forge review state is not {snapshot.approved_state_label}"
    )
    carried: list[dict[str, str]] = []
    not_carried = None
    if (
        updates is not None and latest and latest["verdict"] == "approved"
        and latest["commit_id"] != pr.head
    ):
        carried, not_carried = updates(latest["commit_id"])
    approval_reasons = []
    conditions = [
        (
            latest is not None and latest["verdict"] == "approved",
            "latest tagged review is not approved",
        ),
        (
            latest is not None
            and (latest["commit_id"] == pr.head or bool(carried)),
            "latest review is not at the PR head",
        ),
        (
            implementation is not None and implementation.head == pr.head,
            "implementation worktree HEAD differs or is unavailable",
        ),
        (
            not newer(latest_stop, latest),
            "a STOPPED comment is newer than the review",
        ),
        (approving_state and not latest_review.dismissed, state_reason),
        (not newer(amendment, latest), "Task was amended after the review"),
    ]
    approval_reasons.extend(
        reason for passed, reason in conditions if not passed
    )
    approved = not approval_reasons
    action_conditions = [
        ("merged", pr.merged),
        ("closed", pr.state == "closed"),
        ("address_findings", approved and gates["unaddressed_findings"]),
        ("merge", approved and merge_instruction is not None
         and merge_hold is None and not gates["stopped"]
         and not gates["needs_decision"]),
        ("approved", approved),
        ("stopped", gates["stopped"]),
        ("needs_decision", gates["needs_decision"]),
        ("checkpoint", gates["budget_exhausted"] and extension_available),
        ("needs_decision", gates["budget_exhausted"]),
        ("open_threads", gates["unanchored_findings"]),
        ("address_findings", gates["unaddressed_findings"]),
        (
            "push",
            gates["not_pushed"] or (same_head and not gates["task_amended"]),
        ),
        (
            "reviewer_live",
            reviewer_live and not any(r["current"] for r in reviews),
        ),
        ("launch_review", True),
    ]
    action = next(a for a, applies in action_conditions if applies)
    reasons = {
        "merged": ["PR is merged"],
        "closed": ["PR is closed without a merge"],
        "approved": ["all six approval conditions hold"],
        "merge": ["approved with a standing merge instruction and no hold"],
        "stopped": [
            "STOPPED is newer than the latest ordinary general DECISION"
        ],
        "needs_decision": [
            "a Developer decision or budget extension is required"
        ],
        "checkpoint": [
            "the review budget is used up and an automatic extension is"
            " available"
        ],
        "open_threads": ["a blocking finding has no root comment"],
        "address_findings": [
            f"{fid} needs a new disposition" for fid in unaddressed
        ],
        "push": [
            "push a clean changed revision matching the PR branch and head"
        ],
        "launch_review": ["review launch gates are clear"],
        "reviewer_live": [
            "Reviewer for the current head is live; no current review exists"
        ],
    }[action]
    final_run, permitted = None, None
    if config.final_run is not None:
        script = config.final_run.script
        reason = None
        if approved:
            reason = (
                "nothing compared the changed files" if run_reason is None
                else run_reason(latest["base"], latest["head"], [
                    r["head"] for r in reversed(runs)
                    if r["result"] == "passed" and r["script"] == script])
            )
        final_run, permitted = final_run_state(
            script, reason, runs, decisions,
            [latest["head"], *(update["head"] for update in carried)]
            if approved else None,
        )
    acted = bool(
        latest
        and (
            any(newer(d, latest) for d in decisions)
            or any(newer(f["latest_disposition"], latest) for f in findings)
        )
    )
    return {
        "next_action": action,
        "reasons": reasons,
        "target": {
            "pr": pr.number,
            "head": pr.head,
            "head_branch": pr.head_branch,
            "base": base,
            "base_tip": base_tip,
            "base_branch": pr.base_branch,
        },
        "capabilities": {
            "can_resolve_threads": snapshot.can_resolve_threads,
            "can_read_thread_resolution": snapshot.can_read_thread_resolution,
            "can_read_branch_rules": snapshot.can_read_branch_rules,
        },
        "pending_drafts": list(snapshot.pending_drafts),
        "pending_draft": bool(snapshot.pending_drafts
                              and snapshot.protects_pending_drafts),
        "can_resolve_threads": snapshot.can_resolve_threads,
        "can_read_thread_resolution": snapshot.can_read_thread_resolution,
        "can_read_branch_rules": snapshot.can_read_branch_rules,
        "pr": asdict(pr),
        "task": task,
        "implementation_report": report,
        "closes_issue": closes_issue(pr.evidence.body),
        "effective_task": effective_task,
        "merge_instruction": merge_instruction,
        "merge_hold": merge_hold,
        "ci_exception": ci_exception,
        "closing_pass": closing_pass,
        "review_start": config.review_start or "checks_passed",
        "local_ci": None if config.local_ci is None else {
            "wait_minutes": config.local_ci.wait_minutes,
            "script": config.local_ci.script,
            "result": local_result,
        },
        "final_run": final_run,
        "final_run_permitted": permitted,
        "task_body_stale": task_stale,
        "reviews": reviews,
        "current_review_unacted": (
            latest if latest and latest["current"] and not acted else None
        ),
        "findings": findings,
        "optional_findings": [
            {"finding": f["finding"], "title": f["title"],
             "disposition": f["latest_disposition"]}
            for f in findings if f["severity"] == "optional"
        ],
        "unaddressed_findings": unaddressed,
        "decisions": decisions,
        "general_decisions": general_decisions,
        "stops": stops,
        "extensions": extensions,
        "budget": {
            "effective": effective,
            "used": used,
            "remaining": effective - used,
            "extension_step": config.extension_step,
            "automatic_extension_available": extension_available,
        },
        "gates": gates,
        "approval": {
            "approved": approved,
            "reasons": approval_reasons,
            "reviewed_head": latest["commit_id"] if approved else None,
            "base_updates": carried if approved else [],
            "not_carried": not_carried,
        },
        "worktrees": [
            {"path": str(w.root), "head": w.head, "branch": w.branch}
            for w in worktrees
        ],
        "diagnostics": diagnostics,
    }


def final_run_state(
    script: str, reason: str | None, runs: list[dict], decisions: list[dict],
    chain: list[str] | None,
) -> tuple[dict, dict]:
    """``final_run`` of ``status`` (§7.9, #273), and what the permissions for
    it amount to, which only the tool's own decisions read.

    ``chain`` holds the reviewed commit and its base updates, oldest first;
    None while the head is not approved. Only what names one of them counts.
    """
    state = {
        "script": script, "needed": None, "reason": None, "result": None,
        "record": None, "without_result": [], "another_run_allowed": False,
    }
    permitted = {"merge": False, "unanswered_start": False}
    if chain is None:
        return state, permitted

    def shown(run: dict) -> dict:
        return {key: run[key] for key in ("id", "created_at", "head")}

    decided = ended = start = None
    for run in runs:
        if run["head"] not in chain:
            continue
        if run["result"] == "started":
            if start:
                state["without_result"].append(shown(start))
            start = run
            continue
        start, ended = None, run
        # A pass of another script is none, but a failure stays one.
        if run["result"] == "failed" or run["script"] == script:
            decided = run
    if start:
        state["without_result"].append(shown(start))
    state.update(needed=reason is not None, reason=reason)
    if decided:
        state.update(result=decided["result"], record=shown(decided))

    # A permission ends with the next result, of whatever script. Only the
    # latest ``ci-exception`` counts, and only the latest ``final-run``
    # decision can be newer than anything that an earlier one is newer than.
    exception = permission = None
    for decision in decisions:
        prose = decision["body"].partition("\n")[2].lstrip("\r\n")
        if decision["kind"] == "ci-exception":
            found = read_ci_exception(prose)
            if found["head"] in chain:
                exception = {**decision, "blockers": found["blockers"]}
        elif decision["kind"] == "final-run" and read_second_line(
                prose, FINAL_RUN_PERMISSION, "head") in chain:
            permission = decision
    state["another_run_allowed"] = (
        state["result"] == "failed" and newer(permission, ended))
    permitted["merge"] = newer(exception, ended) and {
        "kind": "final_run", "result": state["result"],
    } in exception["blockers"]
    permitted["unanswered_start"] = newer(start, permission)
    return state, permitted


def final_run_blockers(state: dict) -> list[dict]:
    """The entry of a final run that is needed and has not passed."""
    run = state["final_run"]
    if not run or not run["needed"] or run["result"] == "passed":
        return []
    if run["result"] == "failed":
        message = (
            f'the final run failed at {run["record"]["head"]} (comment'
            f' {run["record"]["id"]})'
        )
    else:
        message = (
            f'no final run has passed for {state["target"]["head"]}; starts'
            f' without a result: {len(run["without_result"])}'
        )
    return [{
        "kind": "final_run", "result": run["result"], "message": message,
        "flag": ("--accept-ci-exception"
                 if state["final_run_permitted"]["merge"] else None),
    }]


def merge_blockers(
    state: dict, ci: dict, pr_checks: str | None,
) -> list[dict]:
    """Everything that keeps ``pr merge`` from merging now (§7.10, #272).

    ``status`` shows the list and ``pr merge`` decides by it. ``flag`` is the
    option with which ``pr merge`` goes past an entry at this moment.
    """
    return [
        *review_blockers(state), *ci_blockers(state, ci, pr_checks),
        *final_run_blockers(state),
    ]


def hold_in_one_line(hold: dict) -> str:
    """The review and the text of a merge hold, for a one-line message."""
    text = " ".join(hold["text"].splitlines())
    return f'merge hold in review {hold["review_id"]}: {text}'


def review_blockers(state: dict) -> list[dict]:
    """The entries that do not come from the checks."""
    def blocker(kind: str, message: str, flag: str | None = None) -> dict:
        return {"kind": kind, "message": message, "flag": flag}

    found = [
        blocker("not_approved", reason)
        for reason in state["approval"]["reasons"]
    ]
    if state["gates"]["unaddressed_findings"]:
        found.append(blocker(
            "unaddressed_findings",
            "unaddressed_findings: " + ", ".join(state["unaddressed_findings"])
        ))
    if state["pr"]["state"] != "open" or state["pr"]["merged"]:
        found.append(blocker("not_open", "PR is not open"))
    hold = state.get("merge_hold")
    if hold:
        found.append(blocker(
            "merge_hold", f"{hold_in_one_line(hold)}; "
            "Developer review and explicit --accept-merge-hold required",
            "--accept-merge-hold" if hold["released"] else None,
        ))
    target = state["target"]
    latest = state["reviews"][-1] if state["reviews"] else None
    # The review's own base decides at the head that it reviewed. At any
    # other head the merge-base does: it is the tip once the head contains it.
    if latest and target["base_tip"] != (
        latest["base"] if latest["head"] == target["head"]
        else target["base"]
    ):
        # No flag, although --accept-moved-base accepts it: no record says
        # that the Developer did.
        found.append(blocker(
            "base_moved",
            "base branch moved since the approving review; merge the base"
            " into the PR branch, or ask the Developer for explicit"
            " --accept-moved-base"
        ))
    return found


def ci_blockers(state: dict, ci: dict, pr_checks: str | None) -> list[dict]:
    """The entries that come from the checks in ``ci``, the record of §7.9."""
    def shown(text: str) -> str:
        # Forge text: anyone may post a status under any name. It stays on
        # one line, also for str.splitlines().
        text = visible(text).replace("\n", "\\x0a")
        return text.replace("\u2028", "\\u2028").replace(
            "\u2029", "\\u2029")

    head, summary, checks = ci["head"], ci["summary"], ci["checks"]
    latest = state["reviews"][-1] if state["reviews"] else None
    required, accepts_local = (
        merge_requirements(latest["body"]) if latest else ((), False)
    )
    found = [
        {"kind": "ci_check", "name": c["name"], "result": c["result"],
         "message": f'check "{shown(c["name"])}" at {head} is'
                    f' {c["result"]}'}
        for c in checks if c["result"] in ("failed", "pending")
    ]
    found += [
        {"kind": "ci_run", "id": run["id"],
         "message": f'workflow run {run["id"]} at {head} has not completed'
                    f' ({shown(run["status"])})'}
        for run in ci["unfinished_runs"]
    ]
    if summary == "unavailable":
        found.append({
            "kind": "ci_unavailable",
            "message": f"the checks at {head} cannot be read:"
                       f' {shown(ci["reason"])}',
        })
    if summary == "none" and pr_checks != "none":
        found.append({
            "kind": "ci_none",
            "message": f"no check was found at {head}; a repository that runs"
                       ' no checks on pull requests has the line "pr_checks":'
                       ' "none" in .agent-squad/config.json, and the'
                       " Developer decides about it",
        })
    # What cannot be read cannot be missed.
    for name in required if summary != "unavailable" else ():
        results = [c["result"] for c in checks if c["name"] == name]
        found += [
            {"kind": "required_check", "name": name, "result": result,
             "message": f'check "{shown(name)}", which review'
                        f' {latest["id"]} requires, '
                        + ("was skipped" if result else "was not found")
                        + f" at {head}"}
            for result in (results or [None]) if result in ("skipped", None)
        ]
    local = state["local_ci"]
    # What a review said about a local pass holds only at the head that it
    # reviewed: nothing else would test a base update (#250).
    local_pass = bool(
        accepts_local and latest["head"] == head and local and local["result"]
        and local["result"]["result"] == "passed"
        and summary == "pending" and not any(c["running"] for c in checks)
    )
    exception = state["ci_exception"]
    allowed = count_entries(exception["blockers"] if exception else [])
    for entry in found:
        key = next(iter(count_entries([entry])))
        entry["flag"] = None
        if allowed[key]:
            allowed[key] -= 1
            entry["flag"] = "--accept-ci-exception"
        elif local_pass and (
            entry["kind"] == "ci_run" or entry.get("result") == "pending"
            or entry["kind"] == "required_check" and entry["result"] is None
            and ci["unfinished_runs"]
        ):
            entry["flag"] = "--accept-local-ci"
    return found
