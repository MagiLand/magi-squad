"""Git discovery and schema 2 configuration;

no review state is stored locally.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit

from . import events
from .validation import JsonValidator

CONTROL_DIRECTORY_NAME = ".agent-squad"
REVIEW_DIRECTORY_NAME = ".agent-squad-review"
LOCAL_EXCLUDE_PATTERNS = (".agent-squad/", ".agent-squad-review/")
# What an absent review_extension_step and automatic_review_extensions mean
# (spec §9, #241).
DEFAULT_EXTENSION_STEP = 3
DEFAULT_AUTOMATIC_EXTENSIONS = 1
# An Implementer's name is the prefix alone or the prefix, a hyphen, and one
# of these words (spec §3.4, #254).
NAME_WORDS = (
    "alfa", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel",
    "india", "juliett", "kilo", "lima", "mike", "november", "oscar", "papa",
    "quebec", "romeo", "sierra", "tango", "uniform", "victor", "whiskey",
    "xray", "yankee", "zulu",
)
DEFAULT_AGENT_NAME = "implementer"
# Herdr allows an agent name 32 characters, and "-november" takes nine.
PREFIX_LIMIT = 23


class MagiSquadError(Exception):
    """An actionable command failure."""


class ConfigurationError(MagiSquadError):
    """An invalid configuration."""


class GateError(MagiSquadError):
    """An action refused by the review protocol (exit 4)."""


class RetainedError(MagiSquadError):
    """Resources retained, or a published Task mirror to repair (exit 3)."""


class AgentKind(StrEnum):
    CLAUDE = "claude"
    CODEX = "codex"


V = JsonValidator(ConfigurationError)


def decode_json(content: str) -> object:
    """Read strict JSON, including duplicate-key and non-finite rejection."""

    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON field: {key}")
            result[key] = value
        return result

    def constant(value: str) -> None:
        raise ValueError(f"invalid JSON constant: {value}")

    return json.loads(
        content, object_pairs_hook=pairs, parse_constant=constant
    )


@dataclass(frozen=True)
class ForgeConfiguration:
    kind: str
    owner: str
    repo: str
    base_url: str | None = None


@dataclass(frozen=True)
class ImplementerConfiguration:
    # The prefix of every Implementer's Herdr agent name (spec §9, #254).
    agent_name: str
    kind: AgentKind
    forge_account: str
    token_file: str | None = None

    @property
    def names(self) -> tuple[str, ...]:
        """Every Implementer name: the bare prefix, then those of the pool
        in its order (spec §3.4)."""
        return self.agent_name, *self.pool

    @property
    def pool(self) -> tuple[str, ...]:
        """The names that ``implementer launch`` gives out."""
        return tuple(f"{self.agent_name}-{word}" for word in NAME_WORDS)


@dataclass(frozen=True)
class ReviewerConfiguration:
    kind: AgentKind
    start_args: tuple[str, ...]
    forge_account: str
    token_file: str | None = None


@dataclass(frozen=True)
class LocalCIConfiguration:
    """The fallback for checks that no runner takes (spec §9, #236)."""

    wait_minutes: int
    # A path from the top of the repository.
    script: str
    # Patterns of the kind review_before_merge_paths holds; None: absent.
    excluded_paths: tuple[str, ...] | None = None


@dataclass(frozen=True)
class FinalRunConfiguration:
    """The run of a script after the approval (spec §9, #273)."""

    # A path from the top of the repository.
    script: str
    # Patterns of the kind review_before_merge_paths holds: the files whose
    # change needs no run, and the exceptions to them; None: absent.
    skip_paths: tuple[str, ...] | None = None
    skip_exceptions: tuple[str, ...] | None = None


@dataclass(frozen=True)
class CoordinatorConfiguration:
    """The agent that assigns issues to the Implementers (spec §9, #243)."""

    # The whole Herdr agent name, not a prefix.
    agent_name: str
    kind: AgentKind


@dataclass(frozen=True)
class Configuration:
    schema_version: int
    forge: ForgeConfiguration
    implementer: ImplementerConfiguration
    reviewer: ReviewerConfiguration
    developer_accounts: tuple[str, ...]
    base_branch: str
    max_review_passes: int
    merge_method: str
    worktree_root: str
    scratch_root: str
    # The label pr create puts on every PR it opens (#174); None: no label.
    pr_hold_label: str | None = None
    # The path check's own patterns (spec §6.6, #200); None: field absent.
    review_before_merge_paths: tuple[str, ...] | None = None
    # When a review may start (spec §9, #235); None: field absent.
    review_start: str | None = None
    # When a local run may stand in for the forge's CI; None: field absent.
    local_ci: LocalCIConfiguration | None = None
    # Automatic extensions of the review budget (spec §7.8, #241); None:
    # field absent, which means the default that the two properties give.
    review_extension_step: int | None = None
    automatic_review_extensions: int | None = None
    # Whether pull requests are expected to have checks (spec §9, #272);
    # None: field absent, which means ``expected``.
    pr_checks: str | None = None
    # The run that ``pr merge`` requires after the approval (#273); None:
    # field absent, and then no such run is needed.
    final_run: FinalRunConfiguration | None = None
    # The Coordinator (#243); None: field absent, and then there is none.
    coordinator: CoordinatorConfiguration | None = None

    @property
    def extension_step(self) -> int:
        """The reviews that one extension adds."""
        return (DEFAULT_EXTENSION_STEP if self.review_extension_step is None
                else self.review_extension_step)

    @property
    def coordinator_name(self) -> str | None:
        """What ``issue view`` and ``status`` report (spec §10.2, #243)."""
        return self.coordinator and self.coordinator.agent_name

    @property
    def automatic_extensions(self) -> int:
        """The extensions of one PR that need no Developer answer."""
        return (DEFAULT_AUTOMATIC_EXTENSIONS
                if self.automatic_review_extensions is None
                else self.automatic_review_extensions)

    @classmethod
    def from_dict(cls, value: object) -> Configuration:
        data = V.require_object(value, "configuration")
        if data.get("schema_version") == 1:
            raise ConfigurationError(
                "schema 1 is unsupported; move config.json aside and rerun "
                "magi-squad init with both accounts"
            )
        V.check_fields(
            data,
            required={
                "schema_version",
                "forge",
                "implementer",
                "reviewer",
                "base_branch",
                "max_review_passes",
                "merge_method",
                "worktree_root",
                "scratch_root",
            },
            optional={
                "developer_accounts", "identity_mode", "approver_accounts",
                "pr_hold_label", "review_before_merge_paths",
                "review_start", "local_ci", "review_extension_step",
                "automatic_review_extensions", "pr_checks", "final_run",
                "coordinator",
            },
            path="configuration",
        )
        if V.require_int(data["schema_version"], "schema_version") != 2:
            raise ConfigurationError("schema_version must equal 2")
        forge = V.require_object(data["forge"], "forge")
        V.check_fields(
            forge, required={"kind", "owner", "repo"},
            optional={"base_url"}, path="forge",
        )
        if forge["kind"] not in ("github", "forgejo"):
            raise ConfigurationError("forge.kind must be github or forgejo")
        for key in ("owner", "repo"):
            text = V.require_string(forge[key], f"forge.{key}")
            if re.search(r"[/\s]", text):
                raise ConfigurationError(
                    f"forge.{key} cannot contain / or whitespace"
                )
        implementer = V.require_object(data["implementer"], "implementer")
        reviewer = V.require_object(data["reviewer"], "reviewer")
        V.check_fields(
            implementer,
            required={"kind", "forge_account"},
            optional={"agent_name", "agent_names", "token_file"},
            path="implementer",
        )
        V.check_fields(
            reviewer,
            required={"kind", "start_args", "forge_account"},
            optional={"token_file"},
            path="reviewer",
        )
        if forge["kind"] == "forgejo":
            forge = {
                **forge, "base_url": validate_base_url(forge.get("base_url")),
            }
            for label, role in (
                ("implementer", implementer), ("reviewer", reviewer),
            ):
                V.require_absolute_path(
                    role.get("token_file"), f"{label}.token_file",
                )
        else:
            for data_part, key, label in (
                (forge, "base_url", "forge.base_url"),
                (implementer, "token_file", "implementer.token_file"),
                (reviewer, "token_file", "reviewer.token_file"),
            ):
                if key in data_part:
                    raise ConfigurationError(
                        f"{label} is only allowed when forge.kind is forgejo"
                    )
        name = validate_agent_name(implementer)
        kinds = [
            V.require_enum(role["kind"], f"{label}.kind", AgentKind)
            for label, role in [
                ("implementer", implementer),
                ("reviewer", reviewer),
            ]
        ]
        accounts = [
            V.require_string(role["forge_account"], f"{label}.forge_account")
            for label, role in [
                ("implementer", implementer),
                ("reviewer", reviewer),
            ]
        ]
        # v0.6.x init wrote both keys into every configuration; only their
        # dual-mode values remain accepted.
        if (
            data.get("identity_mode", "dual") != "dual"
            or data.get("approver_accounts", []) != []
        ):
            raise ConfigurationError(
                "single-identity mode was removed in v0.7.0; move config.json"
                " aside and rerun magi-squad init with two accounts"
            )
        if accounts[0].casefold() == accounts[1].casefold():
            raise ConfigurationError(
                "Implementer and Reviewer accounts must differ"
            )
        args = string_list(reviewer["start_args"], "reviewer.start_args")
        developers = string_list(
            data.get("developer_accounts", []), "developer_accounts"
        )
        if any(
            login.casefold() == accounts[1].casefold() for login in developers
        ):
            raise ConfigurationError(
                "developer_accounts must exclude the Reviewer"
            )
        branch = V.require_string(data["base_branch"], "base_branch")
        if re.search(r"\s", branch) or ".." in branch:
            raise ConfigurationError(
                "base_branch cannot contain whitespace or .."
            )
        budget = V.require_int(data["max_review_passes"], "max_review_passes")
        if budget < 1:
            raise ConfigurationError("max_review_passes must be positive")
        method = V.require_string(data["merge_method"], "merge_method")
        if method not in ("merge", "squash"):
            raise ConfigurationError("merge_method must be merge or squash")
        roots = [
            V.require_string(data[key], key)
            for key in ("worktree_root", "scratch_root")
        ]
        # Absent means no label; null is a wrong type like any other.
        hold = (
            validate_label_name(data["pr_hold_label"], "pr_hold_label")
            if "pr_hold_label" in data else None
        )
        paths = (
            validate_path_patterns(
                data["review_before_merge_paths"], "review_before_merge_paths",
            )
            if "review_before_merge_paths" in data else None
        )
        start = data.get("review_start")
        if "review_start" in data and start not in (
            "checks_passed", "checks_not_failed",
        ):
            raise ConfigurationError(
                "review_start must be checks_passed or checks_not_failed"
            )
        local = (
            validate_local_ci(data["local_ci"]) if "local_ci" in data
            else None
        )
        step, automatic = (
            validate_minimum(data[key], key, minimum) if key in data else None
            for key, minimum in (
                ("review_extension_step", 1),
                ("automatic_review_extensions", 0),
            )
        )
        checks = data.get("pr_checks")
        if "pr_checks" in data and checks not in ("expected", "none"):
            raise ConfigurationError("pr_checks must be expected or none")
        implementers = ImplementerConfiguration(
            name, kinds[0], accounts[0], implementer.get("token_file"),
        )
        return cls(
            2,
            ForgeConfiguration(**forge),
            implementers,
            ReviewerConfiguration(
                kinds[1], args, accounts[1], reviewer.get("token_file"),
            ),
            developers,
            branch,
            budget,
            method,
            *roots,
            hold,
            paths,
            start,
            local,
            step,
            automatic,
            checks,
            validate_final_run(data["final_run"]) if "final_run" in data
            else None,
            validate_coordinator(data["coordinator"], implementers)
            if "coordinator" in data else None,
        )

    def to_dict(self) -> dict[str, object]:
        value = json.loads(json.dumps(asdict(self)))
        for section, field in (
            ("forge", "base_url"), ("implementer", "token_file"),
            ("reviewer", "token_file"),
        ):
            if value[section][field] is None:
                del value[section][field]
        # Absent, not null: a configuration without the field keeps its
        # earlier shape (#174).
        for field in (
            "pr_hold_label", "review_before_merge_paths", "review_start",
            "local_ci", "review_extension_step",
            "automatic_review_extensions", "pr_checks", "final_run",
            "coordinator",
        ):
            if value[field] is None:
                del value[field]
        if self.local_ci is not None and self.local_ci.excluded_paths is None:
            del value["local_ci"]["excluded_paths"]
        for field in ("skip_paths", "skip_exceptions"):
            if self.final_run and getattr(self.final_run, field) is None:
                del value["final_run"][field]
        return value

    def account(self, role: str) -> str:
        if role not in ("implementer", "reviewer"):
            raise ConfigurationError(f"unknown role: {role}")
        return getattr(self, role).forge_account


def validate_agent_name(implementer: dict[str, object]) -> str:
    """The prefix of the Implementers' names (spec §9, #254)."""
    if "agent_names" in implementer:
        raise ConfigurationError(
            "implementer.agent_names was removed: delete it; the optional"
            " implementer.agent_name holds the prefix of the Implementers'"
            " names"
        )
    label = "implementer.agent_name"
    name = V.require_string(
        implementer.get("agent_name", DEFAULT_AGENT_NAME), label)
    if re.fullmatch(r"[a-z][a-z0-9_-]*", name) is None:
        raise ConfigurationError(f"{label} is invalid: {name!r}")
    if len(name) > PREFIX_LIMIT:
        raise ConfigurationError(
            f"{label} has {len(name)} characters: {name!r}; it may have at"
            f" most {PREFIX_LIMIT}, because it is the prefix of names such as"
            " <agent_name>-november and Herdr allows a name 32 characters"
        )
    return name


def validate_coordinator(
    value: object, implementer: ImplementerConfiguration,
) -> CoordinatorConfiguration:
    """The object ``coordinator`` (spec §9, #243). Its name must not be one
    that finds an Implementer or a Reviewer."""
    data = V.require_object(value, "coordinator")
    V.check_fields(
        data, required={"agent_name", "kind"}, optional=set(),
        path="coordinator",
    )
    label = "coordinator.agent_name"
    name = V.require_string(data["agent_name"], label)
    if re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name) is None:
        raise ConfigurationError(
            f"{label} is invalid: {name!r}; it has 1 to 32 characters,"
            " lowercase letters, digits, _ and -, and begins with a letter"
        )
    if name in implementer.names:
        raise ConfigurationError(
            f"{label} is a name that an Implementer can have: {name!r}")
    if name.startswith("reviewer-"):
        raise ConfigurationError(
            f"{label} must not begin with reviewer-, as the names of the"
            f" Reviewers do: {name!r}"
        )
    return CoordinatorConfiguration(
        name, V.require_enum(data["kind"], "coordinator.kind", AgentKind))


def validate_minimum(value: object, label: str, minimum: int) -> int:
    """An integer of at least ``minimum``; ``null`` is a wrong type."""
    number = V.require_int(value, label)
    if number < minimum:
        raise ConfigurationError(f"{label} must be at least {minimum}")
    return number


def validate_local_ci(value: object) -> LocalCIConfiguration:
    """The object ``local_ci`` (spec §9, #236)."""
    data = V.require_object(value, "local_ci")
    V.check_fields(
        data, required={"wait_minutes", "script"},
        optional={"excluded_paths"}, path="local_ci",
    )
    minutes = validate_minimum(
        data["wait_minutes"], "local_ci.wait_minutes", 1)
    script = validate_script(data["script"], "local_ci.script")
    label = "local_ci.excluded_paths"
    return LocalCIConfiguration(
        minutes, script,
        validate_path_patterns(data["excluded_paths"], label)
        if "excluded_paths" in data else None,
    )


def validate_final_run(value: object) -> FinalRunConfiguration:
    """The object ``final_run`` (spec §9, #273)."""
    data = V.require_object(value, "final_run")
    patterns = ("skip_paths", "skip_exceptions")
    V.check_fields(
        data, required={"script"}, optional=set(patterns), path="final_run",
    )
    if "skip_exceptions" in data and "skip_paths" not in data:
        raise ConfigurationError(
            "final_run.skip_exceptions needs final_run.skip_paths")
    return FinalRunConfiguration(
        validate_script(data["script"], "final_run.script"),
        *(validate_path_patterns(data[field], f"final_run.{field}")
          if field in data else None for field in patterns),
    )


def validate_script(value: object, label: str) -> str:
    """The path of a script that runs on a checkout of the change."""
    script = V.require_string(value, label)
    if script.startswith(("/", "./")) or ".." in script.split("/"):
        raise ConfigurationError(
            f"{label} must be a path from the top of the repository,"
            " which does not begin with / or ./ and has no .. part"
        )
    return script


def validate_label_name(value: object, label: str) -> str:
    """A label name as configured: non-empty, no surrounding whitespace,
    and no null byte (#174)."""
    if not isinstance(value, str):
        raise ConfigurationError(f"{label} must be a string")
    if not value or value != value.strip() or "\x00" in value:
        raise ConfigurationError(
            f"{label} must be non-empty, without leading or trailing"
            " whitespace or null bytes"
        )
    return value


def validate_path_patterns(value: object, label: str) -> tuple[str, ...]:
    """Configured patterns of the path check (spec §6.6, #200): non-empty
    strings without null bytes that do not begin with / or ./, which Git
    would match nothing with. Nothing else about a pattern is checked."""
    patterns = string_list(value, label)
    for index, pattern in enumerate(patterns):
        if pattern.startswith(("/", "./")):
            raise ConfigurationError(
                f"{label}[{index}] must not begin with / or ./: a pattern is"
                " read from the top of the repository"
            )
    return patterns


def validate_base_url(value: object) -> str:
    """Validate the explicitly configured API origin and instance prefix."""
    message = "invalid forge.base_url: "
    if not isinstance(value, str) or not value:
        raise ConfigurationError(message + "an absolute URL is required")
    try:
        parts = urlsplit(value)
        valid_port = parts.port is None or parts.port > 0
        host = parts.hostname
    except ValueError:
        raise ConfigurationError(message + "invalid host or port") from None
    if (
        not host or not parts.netloc or not valid_port
        or re.search(r"[\s\x00-\x1f\x7f]", value)
        or "\\" in value
    ):
        raise ConfigurationError(message + "an absolute URL is required")
    if parts.username is not None or parts.password is not None:
        raise ConfigurationError(message + "embedded credentials are refused")
    if "?" in value or "#" in value:
        raise ConfigurationError(message + "query and fragment are refused")
    if parts.scheme != "https" and not (
        parts.scheme == "http" and host in ("127.0.0.1", "::1", "localhost")
    ):
        raise ConfigurationError(
            message + "HTTPS is required except on loopback"
        )
    return value.rstrip("/")


def string_list(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ConfigurationError(f"{label} must be an array")
    return tuple(
        V.require_string(item, f"{label}[{i}]") for i, item in enumerate(value)
    )


# Git then reads each commit as it was fetched: a replacement ref or a graft
# of the local repository shows it another commit than the one an ID names.
# The graft file cannot exist: Git comments on one that does.
FETCHED_HISTORY = {
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_GRAFT_FILE": f"{os.devnull}/none",
}


def local_git_environment() -> dict[str, str]:
    """The environment of a Git process that must not reach a remote.

    In a partial clone Git fetches a missing object from the remote when a
    command needs it. ``GIT_NO_LAZY_FETCH`` (Git 2.45 and later) makes the
    command fail instead. An earlier Git ignores it, so an empty
    ``GIT_ALLOW_PROTOCOL`` also allows no transport: that fetch then stops
    before it reaches the remote.
    """
    return {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}


def run_git(
    root: Path, *arguments: str, local: bool = False,
    environment: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run Git; with ``local`` it never fetches a missing object. Without
    ``environment`` it gets that of this process."""
    try:
        return subprocess.run(
            ["git", *arguments],
            cwd=root,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            env=local_git_environment() if local else environment,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MagiSquadError(f"git {arguments[0]} failed: {error}") from None


def git_output(root: Path, *arguments: str) -> str:
    result = run_git(root, *arguments)
    if result.returncode:
        raise MagiSquadError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.rstrip("\n")


@dataclass(frozen=True)
class Worktree:
    root: Path
    head: str
    branch: str | None


def worktree_records(
    root: Path, timeout: float = 45,
) -> list[dict[str, bytes]]:
    """What Git lists of each registered worktree, byte for byte: text mode
    would change a carriage return or an invalid byte in a path, and the
    path would then name another folder or none (#263)."""
    try:
        listing = subprocess.run(
            ["git", "worktree", "list", "--porcelain", "-z"],
            cwd=root, shell=False, capture_output=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MagiSquadError(f"git worktree failed: {error}") from None
    if listing.returncode:
        raise MagiSquadError(
            (listing.stderr.strip() or listing.stdout.strip()).decode(
                "utf-8", "replace")
        )
    fields: dict[str, bytes] = {}
    records = []
    for line in listing.stdout.split(b"\0"):
        if line:
            key, _, value = line.partition(b" ")
            fields[key.decode("utf-8", "replace")] = value
        elif fields:
            records.append(fields)
            fields = {}
    return [record for record in records if "worktree" in record]


def resolved(path: Path) -> Path:
    """``path`` without its links, or as it is when they lead nowhere: a
    link to itself or a long chain of links can raise RuntimeError."""
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path


def list_worktrees(
    root: Path, timeout: float = 45,
) -> tuple[Worktree, ...]:
    return tuple(
        Worktree(
            resolved(Path(os.fsdecode(record["worktree"]))),
            record.get("HEAD", b"").decode("utf-8", "replace"),
            record["branch"].decode("utf-8", "replace")
            if "branch" in record else None,
        )
        for record in worktree_records(root, timeout)
    )


def contains(directory: Path, path: Path) -> bool:
    """Whether ``path`` is ``directory`` or lies in it, however it is spelled.

    On a file system that ignores letter case Git keeps the spelling that a
    worktree was registered with. A directory that cannot be read raises, so
    that nothing is deleted on a guess.
    """
    if path.is_relative_to(directory.resolve()):
        return True
    own = os.stat(directory)
    for parent in (path, *path.parents):
        try:
            if os.path.samestat(own, os.stat(parent)):
                return True
        except (FileNotFoundError, NotADirectoryError):
            continue
    return False


def shown(path: str) -> str:
    """A path for an error line: as it is when it holds only printable
    characters, otherwise quoted with its escapes."""
    return path if path.isprintable() else json.dumps(path)


def lies_inside(worktree: Path, directory: Path) -> bool:
    """Whether a worktree, given by the path that Git registered, may exist
    below ``directory``.

    One whose folder the operating system reports as absent does not, since
    nothing can be lost with it. After any other error, and when the folders
    cannot be compared, the answer is yes. The path is asked for before its
    links are resolved, which can turn another error into an absent path.
    """
    try:
        os.lstat(worktree)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        return (
            contains(directory, worktree)
            or contains(directory, resolved(worktree))
        ) and not os.path.samefile(worktree, directory)
    except OSError:
        return True


def refuse_inner_worktrees(primary: Path, directory: Path) -> None:
    """Refuse to remove a worktree that holds another registered one.

    Git and Herdr remove the inner one with it and do not say so, a locked
    one with unsaved files included (#263).
    """
    paths = [os.fsdecode(r["worktree"]) for r in worktree_records(primary)]
    inside = [shown(p) for p in paths if lies_inside(Path(p), directory)]
    if inside:
        raise RetainedError(
            f"{shown(str(directory))} holds another worktree and is not"
            f" removed: {', '.join(inside)}"
        )


@dataclass(frozen=True)
class Repository:
    root: Path
    primary: Path
    common: Path
    configuration: Configuration | None = None
    # Startup facts only; later decisions must call list_worktrees afresh.
    discovered_worktrees: tuple[Worktree, ...] = ()

    @property
    def control_root(self) -> Path:
        return self.primary / CONTROL_DIRECTORY_NAME

    @property
    def configuration_path(self) -> Path:
        return self.control_root / "config.json"

    def resolve_root(self, value: str) -> Path:
        return (self.primary / Path(value).expanduser()).resolve()

    def default_role(self) -> str:
        if self.configuration is not None:
            parent = self.resolve_root(self.configuration.worktree_root)
            if self.root.parent == parent and re.fullmatch(
                r"reviewer-pr[1-9][0-9]*-[0-9a-f]{7}", self.root.name
            ):
                return "reviewer"
        return "implementer"


def discover_git_worktree(start: Path) -> Repository:
    result = run_git(
        start, "rev-parse", "--path-format=relative", "--is-bare-repository",
        "--show-toplevel", "--git-common-dir",
    )
    # Git emits the bare flag before --show-toplevel fails in a bare repo.
    if result.stdout.split("\n", 1)[0] == "true":
        raise MagiSquadError("a non-bare Git worktree is required")
    if result.returncode:
        raise MagiSquadError(result.stderr.strip() or result.stdout.strip())
    _, root_text, common_text = result.stdout.rstrip("\n").split("\n", 2)
    # The top-level path is ./ or a sequence of ../ components, so a newline
    # in the directory's name cannot be mistaken for a field separator.
    root = (start / root_text).resolve()
    common = (start / common_text).resolve()
    worktrees = list_worktrees(root)
    if not worktrees:
        raise MagiSquadError("cannot discover the primary worktree")
    return Repository(
        root, worktrees[0].root, common, discovered_worktrees=worktrees,
    )


def validate_roots(
    repository: Repository, *, writable: bool = False,
    worktrees: tuple[Worktree, ...] | None = None,
) -> None:
    config = repository.configuration
    assert config is not None
    roots = [
        repository.resolve_root(config.worktree_root),
        repository.resolve_root(config.scratch_root),
    ]
    if roots[0].is_relative_to(roots[1]) or roots[1].is_relative_to(roots[0]):
        raise ConfigurationError(
            "worktree_root and scratch_root must not overlap"
        )
    for root in roots:
        for worktree in (
            list_worktrees(repository.root) if worktrees is None else worktrees
        ):
            if root.is_relative_to(worktree.root) and not root.is_relative_to(
                worktree.root / CONTROL_DIRECTORY_NAME
            ):
                raise ConfigurationError(
                    "root inside a worktree must be under .agent-squad/:"
                    f" {root}"
                )
        if writable:
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=root) as stream:
                stream.write(b"root write probe")
                stream.flush()


def load_initialized_repository(start: Path) -> Repository:
    repository = discover_git_worktree(start)
    try:
        if (
            repository.control_root.is_symlink()
            or repository.configuration_path.is_symlink()
        ):
            raise ConfigurationError(
                "control root and config.json must not be symlinks"
            )
        config = Configuration.from_dict(
            decode_json(
                repository.configuration_path.read_text(encoding="utf-8")
            )
        )
        events.observe(config.forge)
        repository = replace(repository, configuration=config)
        validate_roots(repository, worktrees=repository.discovered_worktrees)
        validate_token_files(repository)
        return repository
    except (OSError, ValueError, ConfigurationError) as error:
        raise ConfigurationError(f"{error}; run magi-squad init") from None


def validate_token_files(repository: Repository) -> None:
    """Validate both configured files locally before allowing any request."""
    assert repository.configuration is not None
    if repository.configuration.forge.kind == "forgejo":
        from .forge import ForgeError
        from .forgejo import read_token

        for role in ("implementer", "reviewer"):
            try:
                read_token(repository, role)
            except ForgeError as error:
                raise ConfigurationError(str(error)) from None


def remote_coordinates(url: str) -> tuple[str, str]:
    path = urlsplit(url).path if "://" in url else url.split(":", 1)[-1]
    parts = path.rstrip("/").split("/")
    if len(parts) < 2 or not parts[-2] or not parts[-1]:
        raise ConfigurationError(
            "cannot derive owner/repo from origin; use --owner and --repo"
        )
    return parts[-2], parts[-1].removesuffix(".git")


def atomic_config(path: Path, config: Configuration) -> None:
    """Publish configuration only after its temporary write succeeds."""
    descriptor, temporary = tempfile.mkstemp(
        prefix=".config-", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(config.to_dict(), stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists() or path.is_symlink():
            raise ConfigurationError(
                "config.json appeared during init; rerun to validate it"
            )
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def initialize_repository(
    start: Path,
    *,
    implementer_account: str,
    reviewer_account: str,
    owner: str | None = None,
    repo: str | None = None,
    base_branch: str | None = None,
    forge: str = "github",
    base_url: str | None = None,
    implementer_token_file: str | None = None,
    reviewer_token_file: str | None = None,
    pr_hold_label: str | None = None,
) -> dict[str, object]:
    from .forge import make_forge

    repository = discover_git_worktree(start)
    url = git_output(repository.root, "remote", "get-url", "origin")
    derived_owner, derived_repo = (
        (owner, repo) if owner and repo else remote_coordinates(url)
    )
    defaults = Configuration.from_dict(
        {
            "schema_version": 2,
            "forge": {
                "kind": forge,
                "owner": owner or derived_owner,
                "repo": (repo or derived_repo).removesuffix(".git"),
                **({"base_url": base_url} if base_url is not None else {}),
            },
            "implementer": {
                "agent_name": DEFAULT_AGENT_NAME,
                "kind": "codex",
                "forge_account": implementer_account,
                **({"token_file": implementer_token_file}
                   if implementer_token_file is not None else {}),
            },
            "reviewer": {
                "kind": "claude",
                "start_args": [],
                "forge_account": reviewer_account,
                **({"token_file": reviewer_token_file}
                   if reviewer_token_file is not None else {}),
            },
            "developer_accounts": [],
            "base_branch": base_branch or "main",
            "max_review_passes": 3,
            "merge_method": "merge",
            "worktree_root": ".agent-squad/worktrees",
            "scratch_root": ".agent-squad/review-scratch",
            # An empty name is refused, not taken as absent.
            **({"pr_hold_label": pr_hold_label}
               if pr_hold_label is not None else {}),
        }
    )
    exists = (
        repository.configuration_path.exists()
        or repository.configuration_path.is_symlink()
    )
    if exists:
        repository = load_initialized_repository(start)
    else:
        if repository.control_root.is_symlink():
            raise ConfigurationError("control root must not be a symlink")
        repository = Repository(
            repository.root, repository.primary, repository.common, defaults
        )
    config = repository.configuration
    assert config is not None
    validate_roots(repository)
    validate_token_files(repository)
    # No network operation precedes configuration and token-file validation.
    # Git uses the configured origin; API reads use only the explicit API URL.
    refs = git_output(
        repository.root, "ls-remote", "--symref", "origin", "HEAD"
    )
    match = re.search(r"^ref: refs/heads/(.+)\tHEAD$", refs, re.MULTILINE)
    defaults = replace(
        defaults, base_branch=base_branch or (match[1] if match else "main"),
    )
    if not exists:
        config = defaults
        repository = replace(repository, configuration=config)
    remote_branch = git_output(
        repository.root,
        "ls-remote",
        "--heads",
        "origin",
        f"refs/heads/{config.base_branch}",
    )
    if not remote_branch:
        raise ConfigurationError(
            f"base_branch does not exist on origin: {config.base_branch}"
        )
    make_forge(repository, "implementer").repository_record()
    validate_roots(repository, writable=True)
    repository.control_root.mkdir(parents=True, exist_ok=True)
    exclude = repository.common / "info/exclude"
    if exclude.is_symlink():
        raise ConfigurationError("info/exclude must not be a symlink")
    content = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    missing = [
        p for p in LOCAL_EXCLUDE_PATTERNS if p not in content.splitlines()
    ]
    if missing:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as stream:
            stream.write(
                ("\n" if content and not content.endswith("\n") else "")
                + "\n".join(missing)
                + "\n"
            )
    if not exists:
        atomic_config(repository.configuration_path, config)
        events.observe(config.forge)
    configured, requested = config.to_dict(), defaults.to_dict()
    # An optional field may be absent from either side (#174).
    differences = {
        k: {"configured": configured.get(k), "default": requested.get(k)}
        for k in [*configured, *(k for k in requested if k not in configured)]
        if configured.get(k) != requested.get(k)
    }
    return {
        "configuration_path": str(repository.configuration_path),
        "created": not exists,
        "differences": differences,
    }
