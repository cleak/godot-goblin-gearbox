"""What every verification command shares: the candidate's identity, the frozen profile,
supervised processes, disposable copies of the project, gate records and the run report.

Identity. A verdict is about one source tree. `source_manifest` lists every input file
with the SHA-256 of its exact bytes and `digest` folds the list into one number:

- inside a git repository: what git tracks plus what it neither tracks nor ignores, so
  an untracked script counts and .godot/, artifacts/, .venv/ do not (.gitignore);
- elsewhere: every file outside FIXED_EXCLUDES.

FIXED_EXCLUDES stay out in both cases: reports, caches and the engine's import folder
are outputs, never inputs. The digest is taken before the gates run and again after
them; a run during which an input changed proves nothing and says so.

Copies. A mutant and a parent revision are never built in the working tree:
`copy_candidate` and `export_commit` write a disposable copy elsewhere, and the suites
run there with that copy's own tools/test_shards.py, which takes a slot of the machine's
pool like every other test run.

Status of a gate: pass, fail, tool_error (the tool broke: nothing was judged),
unsupported (this machine or stack cannot judge it), not_applicable (a rule the profile
declared before the run says the gate has no subject) and not_run. Only pass and
not_applicable let a required gate through.

Exit codes of tools/verify.py: 0 every required gate passed; 1 a required gate failed
(the product, or a policy); 2 usage or configuration; 3 no required gate failed and one
could not be judged (tool_error, unsupported, not_run).
"""

from __future__ import annotations

import functools
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ci"))
import gate_support  # noqa: E402
import godot_binary  # noqa: E402
import kit_config  # noqa: E402
import select_suites  # noqa: E402
import slot_pool  # noqa: E402
import test_shards  # noqa: E402

from verification import schema  # noqa: E402

SCHEMA_VERSION = 1
PROFILE_PATH = "tools/verification/profile.json"
REPORT_NAME = "report.json"
LATEST_NAME = "latest.json"
REPORT_TOOL = "verify.py"

PASS = "pass"
FAIL = "fail"
TOOL_ERROR = "tool_error"
UNSUPPORTED = "unsupported"
NOT_APPLICABLE = "not_applicable"
NOT_RUN = "not_run"
# The statuses that let a required gate through.
ACCEPTED = (PASS, NOT_APPLICABLE)
INCONCLUSIVE = "inconclusive"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_INFRASTRUCTURE = 3

# Outputs and caches: never part of a source tree's identity, with or without git.
FIXED_EXCLUDES = frozenset(
    {
        ".git",
        ".godot",
        ".venv",
        ".tools",
        "artifacts",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
    }
)
PARENT_VARIABLE = "VERIFY_PARENT"
RUN_ID_VARIABLE = "VERIFY_RUN_ID"
ENVIRONMENT_VARIABLE = "VERIFY_ENVIRONMENT_ID"
PROFILE_HASH_VARIABLE = "VERIFY_PROFILE_SHA256"
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
# Seconds a suite in a copy may wait for a free test slot before its own timeout starts.
QUEUE_SECONDS = 1800
# Seconds the first run in a fresh copy may take to import the project before its suites start.
IMPORT_SECONDS = 600
TESTS_PLACEHOLDER = "<tests>"
# How `load_error` begins when the runner itself broke. The other reasons it gives are
# about the scripts that ran; this one is about the tool, and nothing was judged.
NO_REPORT = "the test runner wrote no report"


class UsageError(Exception):
    """The command cannot run as asked: arguments, the profile, the registry (exit 2)."""


class ToolFailure(Exception):
    """A tool the verification is built on broke: nothing was judged (tool_error)."""


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest_ = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest_.update(block)
    return digest_.hexdigest()


@functools.cache
def glob_pattern(glob: str) -> re.Pattern[str]:
    """A project-relative glob as a pattern: `*` and `?` stay inside one folder, `**`
    crosses folders, and `folder/**` also matches what lies directly in the folder."""
    parts: list[str] = []
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            parts.append(".*")
            index += 2
        elif glob[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(parts) + r"\Z")


def matches(path: str, globs: Iterable[str]) -> bool:
    """True when the project-relative `path` (forward slashes) fits one of `globs`."""
    return any(glob_pattern(glob).match(path) for glob in globs)


# ---------------------------------------------------------------------------- git


def git(root: Path, *arguments: str) -> str | None:
    """The command's stdout, or None when git is missing or the command fails."""
    try:
        done = subprocess.run(
            ["git", "-c", "core.quotepath=off", *arguments],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    return done.stdout.decode("utf-8", errors="replace") if done.returncode == 0 else None


def head_commit(root: Path) -> str:
    return commit_of(root, "HEAD")


def commit_of(root: Path, revision: str) -> str:
    """The full id of the commit `revision` names; "" when it names none."""
    found = git(root, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
    return (found or "").strip()


def resolve_parent(root: Path, asked: str = "", env: Mapping[str, str] | None = None) -> str:
    """The commit a candidate is measured against: `asked`, else $VERIFY_PARENT, else
    where this branch left the base branch (the rule of tools/ci/select_suites.py). ""
    when there is no git repository or no base. Raises UsageError for a revision that
    was named and does not exist."""
    named = asked or (os.environ if env is None else env).get(PARENT_VARIABLE, "")
    if named:
        commit = commit_of(root, named)
        if not commit:
            raise UsageError(f"the parent revision '{named}' names no commit of this repository")
        return commit
    base = select_suites.default_base(root)
    return (select_suites.base_revision(root, base) or "") if base else ""


def changed_since(root: Path, parent: str) -> list[str] | None:
    """Project-relative paths that differ from `parent`: committed, uncommitted and
    untracked. None when git cannot say."""
    return select_suites.changed_files(root, parent) if parent else None


def file_at(root: Path, revision: str, path: str) -> bytes | None:
    """The bytes of the project-relative `path` in `revision`; None when git says the
    revision holds no such path. Raises ToolFailure when git cannot say: it does not
    start, it cannot read the revision, or the path is there and its bytes are not.
    "Not there" is an answer a gate acts on (a first registry, a new file): a read that
    failed is never taken for it."""
    try:
        done = subprocess.run(
            ["git", "show", f"{revision}:./{path}"], cwd=root, capture_output=True, check=False
        )
        if done.returncode == 0:
            return done.stdout
        # Why it failed, asked apart: the listing of a path the revision lacks is empty.
        listed = subprocess.run(
            ["git", "ls-tree", "-z", revision, "--", path],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError as error:
        raise ToolFailure(f"cannot start git: {error.strerror or error}") from error
    if listed.returncode == 0 and not listed.stdout:
        return None
    said = (listed if listed.returncode else done).stderr.decode("utf-8", errors="replace")
    raise ToolFailure(f"git cannot read {path} of the revision {revision[:12]}: {last_line(said)}")


# ------------------------------------------------------------------------ identity


def _excluded(relative: str) -> bool:
    parts = relative.split("/")
    return any(part in FIXED_EXCLUDES for part in parts) or relative.endswith(".pyc")


def source_files(root: Path) -> list[str]:
    """The project-relative paths of every input file of the tree, sorted. See the top
    of this file for the rule."""
    listed = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if listed is not None:
        names = [name for name in listed.split("\0") if name]
    else:
        names = []
        pending = [root]
        while pending:
            folder = pending.pop()
            for entry in folder.iterdir():
                if entry.is_dir():
                    # A directory link leads out of the tree, or round in a ring.
                    linked = entry.is_symlink() or entry.is_junction()
                    if entry.name not in FIXED_EXCLUDES and not linked:
                        pending.append(entry)
                else:
                    names.append(entry.relative_to(root).as_posix())
    # A tracked file that was deleted is listed by git and is not an input any more.
    return sorted({name for name in names if not _excluded(name) and (root / name).is_file()})


def source_manifest(root: Path) -> dict[str, str]:
    """Path -> SHA-256 of the file's exact bytes, for every input file."""
    return {name: sha256_file(root / name) for name in source_files(root)}


def digest(manifest: Mapping[str, str]) -> str:
    """One number for a manifest: the SHA-256 over "<path>\\0<sha256>\\n" for each
    path in byte order."""
    lines = (f"{name}\0{manifest[name]}\n" for name in sorted(manifest, key=str.encode))
    return sha256_bytes("".join(lines).encode("utf-8"))


def engine_identity(binary: str) -> dict[str, str]:
    """The Godot a run used. On Windows the console program only starts the engine that
    lies beside it, so that file is the one hashed."""
    path = Path(binary)
    stem = path.stem
    twin = path.with_name(stem.removesuffix(godot_binary.CONSOLE_SUFFIX) + path.suffix)
    engine = twin if stem.endswith(godot_binary.CONSOLE_SUFFIX) and twin.is_file() else path
    return {
        "engine_binary": str(path),
        "engine_binary_sha256": sha256_file(engine),
        "engine_version": godot_binary.version_text(path),
    }


def environment_id(env: Mapping[str, str] | None = None) -> str:
    """The worker a run happened on: $VERIFY_ENVIRONMENT_ID, which an operator sets for
    a frozen worker, else a description of this machine's system and Python."""
    named = (os.environ if env is None else env).get(ENVIRONMENT_VARIABLE, "")
    if named:
        return named
    return (
        f"{kit_config.host_platform()}-{kit_config.host_architecture()}-"
        f"python{platform.python_version()}"
    )


# ------------------------------------------------------------------------- profile


@dataclass(frozen=True)
class Profile:
    data: dict
    sha256: str

    @property
    def id(self) -> str:
        return f"{self.data['profile']}-{self.sha256[:16]}"

    def expand(self, pattern: str, config: kit_config.KitConfig) -> str:
        """A path or glob of the profile with <tests> replaced by kit.json's tests.root."""
        return pattern.replace(TESTS_PLACEHOLDER, config.test_root)

    def expanded(self, patterns: Iterable[str], config: kit_config.KitConfig) -> list[str]:
        return [self.expand(pattern, config) for pattern in patterns]


def load_profile(root: Path) -> Profile:
    """The project's verification profile. Raises UsageError when it is missing, is not
    JSON, or does not fit its schema: a profile that cannot be read decides nothing."""
    path = root / PROFILE_PATH
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as error:
        raise UsageError(f"cannot read the verification profile {path}: {error}") from error
    require_fit(data, "profile", f"{PROFILE_PATH} does not fit its schema")
    return Profile(data=data, sha256=sha256_bytes(raw))


# ----------------------------------------------------------------------- processes


@dataclass
class Completed:
    """A program that ran to its end, or was killed with everything it started."""

    command: list[str]
    code: int | None  # None: the timeout passed and the tree was killed
    output: str
    started: str
    ended: str
    seconds: float

    @property
    def timed_out(self) -> bool:
        return self.code is None


def run_process(
    command: list[str],
    timeout: float,
    cwd: Path,
    env: Mapping[str, str] | None = None,
) -> Completed:
    """Run `command` with a time limit, as a process group of its own: past the limit
    the whole tree is killed, and only that tree. Raises ToolFailure when the program
    cannot be started."""
    started = utc_now()
    began = time.monotonic()
    try:
        code, output = slot_pool.run_captured(command, timeout, cwd=cwd, env=env)
    except OSError as error:
        raise ToolFailure(f"cannot start {command[0]}: {error.strerror or error}") from error
    return Completed(command, code, output, started, utc_now(), round(time.monotonic() - began, 1))


def find_program(name: str) -> str:
    """The full path of a program on PATH; "" when there is none."""
    return shutil.which(name) or ""


# -------------------------------------------------------------------------- copies


def copy_candidate(root: Path, files: Iterable[str], destination: Path) -> None:
    """Copy the listed input files of the project at `root` into `destination`."""
    for name in files:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, target)


def export_commit(root: Path, revision: str, destination: Path) -> None:
    """Write the project as it is in `revision` into `destination`. Raises ToolFailure
    when git cannot produce it."""
    try:
        done = subprocess.run(
            # The files as they are committed: a machine's own line-end setting must not
            # make the parent differ from the candidate where nothing changed.
            ["git", "-c", "core.autocrlf=false", "archive", "--format=tar", revision],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError as error:
        raise ToolFailure(f"cannot start git: {error.strerror or error}") from error
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", errors="replace").strip()
        raise ToolFailure(f"git archive {revision} failed: {said}")
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        # "data": no absolute path, no link out of the folder, no device file.
        archive.extractall(destination, filter="data")


def overlay(root: Path, files: Iterable[str], destination: Path, globs: Iterable[str]) -> list[str]:
    """Make the part of `destination` that `globs` name equal to the project at `root`,
    whose input files are `files`: matching files are copied over, and matching files
    that `root` does not have are removed. Returns the paths written or removed."""
    wanted = list(globs)
    chosen = {name for name in files if matches(name, wanted)}
    touched: set[str] = set()
    for path in sorted(destination.rglob("*")):
        relative = path.relative_to(destination).as_posix()
        if path.is_file() and matches(relative, wanted) and relative not in chosen:
            path.unlink()
            touched.add(relative)
    for name in sorted(chosen):
        target = destination / name
        source = root / name
        if not target.is_file() or target.read_bytes() != source.read_bytes():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            touched.add(name)
    return sorted(touched)


@dataclass
class SuiteRun:
    """One tools/test_shards.py run in a copy: the process, and the report it wrote
    (None when it wrote none, which is a broken tool and never a verdict)."""

    process: Completed
    report: dict | None


def run_suite(
    copy: Path,
    suites: Iterable[str],
    *,
    cases: Iterable[str] = (),
    timeout: int,
    godot: str,
    env: Mapping[str, str] | None = None,
) -> SuiteRun:
    """Run suites of the project copied to `copy` with the copy's own test runner, and
    read back what ran. `cases` narrows one suite to those test functions. No suite
    named runs every suite."""
    report = copy / "artifacts" / "verify-suites.json"
    report.unlink(missing_ok=True)
    named = list(suites)
    command = [sys.executable, str(copy / "tools" / "test_shards.py"), *named]
    if not named:
        command.append("--all")
    for case in cases:
        command += ["--case", case]
    command += ["--inventory", "artifacts/verify-suites.json", "--timeout", str(timeout)]
    command += ["--queue-timeout", str(QUEUE_SECONDS)]
    variables = dict(os.environ if env is None else env)
    variables["GODOT_BIN"] = godot
    process = run_process(command, timeout + QUEUE_SECONDS + IMPORT_SECONDS, copy, variables)
    try:
        held = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        held = None
    return SuiteRun(process, held if isinstance(held, dict) else None)


def last_line(text: str) -> str:
    """The last line of what a program printed; "no output" when it printed nothing."""
    return (text.strip().splitlines() or ["no output"])[-1]


def script_errors(report: Mapping) -> list[str]:
    """The broken shards of a tools/test_shards.py report that broke by what their output
    held: a script that did not load or raised a script error (its `shard_failure`)."""
    return [reason for reason in report["broken_shards"] if test_shards.FATAL_MARK in reason]


def load_error(run: SuiteRun) -> str:
    """Why a suite run says nothing about behaviour: "" when it does. A script that did
    not load, a suite that never reported and a runner that wrote no report are not
    test failures: nothing was asserted."""
    if run.process.timed_out:
        return ""
    if run.report is None:
        last = last_line(run.process.output)
        return f"{NO_REPORT} (exit {run.process.code}): {last}"
    fatal = script_errors(run.report)
    if fatal:
        return f"a script did not load or raised a script error ({fatal[0]})"
    if run.report["never_reported"]:
        return f"a suite never reported: {run.report['never_reported'][0]}"
    if run.report["counts"]["executed"]["cases"] == 0:
        return "no test case ran"
    return ""


# --------------------------------------------------------------------------- gates


@dataclass
class Gate:
    """One gate of a run, as the report holds it."""

    name: str
    required: bool
    status: str = NOT_RUN
    detail: str = ""
    command: list[str] = field(default_factory=list)
    exit_code: int | None = None
    started: str = ""
    ended: str = ""
    seconds: float | None = None
    scope: str = ""
    seed: int | None = None
    # What the gate found, in its own shape; `problems` is the short list for a person.
    data: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    artifacts: list[dict[str, str]] = field(default_factory=list)

    def took(self, process: Completed) -> None:
        self.command = process.command
        self.exit_code = process.code
        self.started, self.ended, self.seconds = process.started, process.ended, process.seconds

    def row(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "required": self.required,
            "status": self.status,
            "detail": self.detail,
            "command": self.command,
            "exit_code": self.exit_code,
            "started": self.started,
            "ended": self.ended,
            "seconds": self.seconds,
            "scope": self.scope,
            "seed": self.seed,
            "problems": self.problems,
            "data": self.data,
            "artifacts": self.artifacts,
        }


def verdict(gates: Iterable[Gate]) -> tuple[str, int]:
    """The run's status and exit code from its gates: a required gate that failed fails
    the run; otherwise one that could not be judged leaves it inconclusive."""
    required = [gate for gate in gates if gate.required]
    if any(gate.status == FAIL for gate in required):
        return FAIL, EXIT_FAILED
    if any(gate.status not in ACCEPTED for gate in required):
        return INCONCLUSIVE, EXIT_INFRASTRUCTURE
    return PASS, EXIT_OK


def artifact(root: Path, path: Path) -> dict[str, str]:
    """A file a gate wrote, as the report lists it: its project-relative path (absolute
    when it lies outside the project) and its SHA-256."""
    full = path.resolve()
    shown = full.relative_to(root).as_posix() if root in full.parents else str(full)
    return {"path": shown, "sha256": sha256_file(full)}


def new_run_id(env: Mapping[str, str] | None = None) -> str:
    """$VERIFY_RUN_ID when an operator assigns one, else the UTC time and a random tail.
    Raises UsageError for an id that is no safe folder name."""
    named = (os.environ if env is None else env).get(RUN_ID_VARIABLE, "")
    # fullmatch: `$` also matches before a last line end, and the id names a folder.
    if named and not RUN_ID.fullmatch(named):
        raise UsageError(f"${RUN_ID_VARIABLE} must be letters, digits, '_', '-' and '.': {named!r}")
    return named or f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"


def runs_folder(root: Path, profile: Profile) -> Path:
    return root / profile.data["paths"]["runs"]


def write_json(path: Path, document: Any) -> None:
    gate_support.write_json(path, document)


def read_json(path: Path) -> Any:
    """The JSON a file holds. Raises UsageError when it cannot be read or parsed."""
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise UsageError(f"cannot read {path}: {error}") from error


def require_fit(
    document: Any, schema_name: str, said: str, error: type[Exception] = UsageError
) -> None:
    """Raise `error` unless `document` fits the schema `schema_name`: `said`, then the
    first five things that are wrong with it."""
    found = schema.problems(document, schema_name)
    if found:
        raise error(f"{said}: " + "; ".join(found[:5]))
