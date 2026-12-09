#!/usr/bin/env python3
"""devtools.py - drive a running Godot debug build through the DevTools autoload.

The game (addons/agent_devtools) polls a mailbox folder in its user:// folder: one file per
command, one file per reply, so several clients can talk to one game at once. Start the game,
then talk to it:

    $env:GODOT_AGENT_SESSION = "agent-1"     # the same value for the game and for this CLI
                                              # (bash: export GODOT_AGENT_SESSION=agent-1)
    pwsh ./tools/godot.ps1                    # in another terminal, or as a background job;
                                              # Linux with no display: xvfb-run -a pwsh ...
    uv run python tools/devtools.py wait      # a windowed Godot can detach from its shell:
                                              # poll for it, do not sleep
    uv run python tools/devtools.py ping
    uv run python tools/devtools.py screenshot --filename menu.png
    uv run python tools/devtools.py scene-tree --depth 3
    uv run python tools/devtools.py get-state --node Player
    uv run python tools/devtools.py input list
    uv run python tools/devtools.py input tap interact
    uv run python tools/devtools.py input sequence <tests>/sequences/<name>.json
    uv run python tools/devtools.py performance
    uv run python tools/devtools.py validate-all
    uv run python tools/devtools.py validate-all --strict # warnings fail too
    uv run python tools/devtools.py call <command>        # a command the game registered
    uv run python tools/devtools.py capabilities          # what this game and build support
    uv run python tools/devtools.py snapshot --read <node>:<property>   # clocks, state, digest
    uv run python tools/devtools.py events --after 12     # the game's events after a cursor
    uv run python tools/devtools.py input schedule <tests>/sequences/<name>.schedule.json
    uv run python tools/devtools.py trace-start --fixture <command> --every 30
    uv run python tools/devtools.py trace-stop            # saves artifacts/traces/<name>.json
    uv run python tools/devtools.py logs --tail 20
    uv run python tools/devtools.py input clear            # always, before you leave
    uv run python tools/devtools.py quit

Node paths are relative to the current scene ("." is its root) or absolute (/root/Main).

Options (before or after the command):
    --session NAME   mailbox session (default: $GODOT_AGENT_SESSION); one per running game
    --json           print the game's reply as JSON instead of text
Before the command only:
    --project PATH   the Godot project (default: the folder above tools/)

set-state and run-method are refused unless the project setting devtools/allow_mutation is
true. Screenshots land in <user data>/screenshots/, or with a session in
<user data>/screenshots/<session>/; every capture prints its path and `ping` the folder.

<user data> is Godot's folder for the project (`ping` prints it):
    Windows  %APPDATA%\\Godot\\app_userdata\\<project name>
    Linux    $XDG_DATA_HOME/godot/app_userdata/<project name>; without an absolute
             XDG_DATA_HOME, $HOME/.local/share/godot/app_userdata/<project name>
    macOS    $HOME/Library/Application Support/Godot/app_userdata/<project name>
The game and this client find it from those variables: give both the same values.

Files, in <user data>/devtools/ (devtools_<session>/ with a session):
    commands/<id>.json   written here, removed by the game once read
    results/<id>.json    the reply to command <id>, removed here once read
    log.jsonl            the game's DevTools log (`logs` reads it)

Exit codes:
    0  the command succeeded
    1  the game answered and the command failed (assert failed, node missing, refused)
    2  bad usage (arguments, an unreadable file, no project.godot, no user data folder, a
       mailbox this user cannot write)
    3  no answer in time (game not running, another session, or not a debug build); at once
       when no game has made the session's mailbox. Only the game makes that folder.

Results go to stdout, diagnostics to stderr.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROJECT = PROJECT_ROOT
SESSION_ENV = "GODOT_AGENT_SESSION"
MAILBOX_BASENAME = "devtools"
COMMANDS_FOLDER = "commands"
RESULTS_FOLDER = "results"
LOG_NAME = "log.jsonl"
LOG_BLOCK_BYTES = 64 * 1024
UNNAMED_PROJECT = "[unnamed project]"
GODOT_ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r"}

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_NO_RESPONSE = 3

DEFAULT_TIMEOUT_SECONDS = 30.0
POLL_INTERVAL_SECONDS = 0.05
WRITE_ATTEMPTS = 5
WAIT_ATTEMPT_SECONDS = 2.0
SEQUENCE_POLL_INTERVAL_SECONDS = 0.1
SEQUENCE_STATUS_RUNNING = "running"
SEQUENCE_TERMINAL_STATUSES = frozenset({"passed", "failed", "timed_out"})
SCHEDULE_TERMINAL_STATUSES = frozenset({"passed", "failed", "blocked", "timed_out", "cancelled"})
# Below artifacts/: where `trace-stop` saves a recording unless --output says otherwise.
TRACE_FOLDER = "traces"

_active_session = os.environ.get(SESSION_ENV, "")


class UsageError(Exception):
    """The request cannot be sent as given (exit 2)."""


class NoResponseError(TimeoutError):
    """The game did not answer in time (exit 3)."""


class NoMailboxError(NoResponseError):
    """No game has made the session's mailbox, so there is nobody to ask (exit 3)."""


def use_session(name: str) -> str:
    """Make `name` the session every later command of this process goes to, unless the
    call names one itself. Returns the session it replaces, for a caller that puts it back."""
    global _active_session
    before = _active_session
    _active_session = name
    return before


def sanitize_session_name(raw_session: str) -> str:
    """The file-name-safe session the autoload derives (dev_tools_mailbox.gd)."""
    sanitized = "".join(
        character if character.isascii() and (character.isalnum() or character in "_-.") else "_"
        for character in raw_session.strip()
    )
    return sanitized.strip(".")


def mailbox_folder_name(session: str) -> str:
    """The mailbox folder: devtools, or devtools_<session> when a session is set."""
    safe_session = sanitize_session_name(session)
    return f"{MAILBOX_BASENAME}_{safe_session}" if safe_session else MAILBOX_BASENAME


def get_mailbox_paths(user_data: Path, session: str | None = None) -> dict[str, Path]:
    """One session's mailbox: its folder, the command and result folders, the log file."""
    active = _active_session if session is None else session
    root = user_data / mailbox_folder_name(active)
    return {
        "root": root,
        "commands": root / COMMANDS_FOLDER,
        "results": root / RESULTS_FOLDER,
        "log": root / LOG_NAME,
    }


def new_command_id() -> str:
    """A file-name-safe id no other client has; ids sort in the order they were made."""
    return f"{time.time_ns():016x}{uuid.uuid4().hex[:16]}"


def godot_string(text: str, start: int) -> tuple[str, int]:
    """The string whose opening quote is text[start], and the index after its closing quote.

    Unescaped as Godot reads a project file (VariantParser): \\b \\t \\n \\f \\r, \\uXXXX,
    \\UXXXXXX, and any other character after a backslash stands for itself. A tab or a line
    break may stand in the string as it is.
    """
    parts: list[str] = []
    position = start + 1
    while position < len(text) and text[position] != '"':
        character = text[position]
        position += 1
        if character == "\\" and position < len(text):
            character = text[position]
            position += 1
            digits = text[position : position + {"u": 4, "U": 6}.get(character, 0)]
            if digits and all(digit in "0123456789abcdefABCDEF" for digit in digits):
                character = chr(int(digits, 16))
                position += len(digits)
            else:
                character = GODOT_ESCAPES.get(character, character)
        parts.append(character)
    # Two \\u escapes may be the halves of one character.
    whole = "".join(parts).encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return whole, position + 1


def read_application_settings(project_file: Path) -> dict[str, str]:
    """The [application] section of project.godot: a value in quotes as Godot reads it
    (godot_string), any other value as it is written.

    A string may run over several lines (a description, a name with a line break): what is
    inside it is no header and no entry, whatever it looks like.
    """
    text = project_file.read_text(encoding="utf-8")
    settings: dict[str, str] = {}
    section = ""
    position = 0
    while position < len(text):
        # One entry: up to the first line end outside a string and outside a comment.
        start = end = position
        strings: dict[int, str] = {}
        while position < len(text) and text[position] != "\n":
            if text[position] == '"':
                strings[position - start], position = godot_string(text, position)
                end = min(position, len(text))
            elif text[position] == ";":
                line_end = text.find("\n", position)
                position = len(text) if line_end < 0 else line_end
            else:
                position += 1
                end = position
        position += 1
        entry = text[start:end]
        stripped = entry.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1]
        elif section == "application" and "=" in entry:
            key, raw = entry.split("=", 1)
            quote = len(entry) - len(raw.lstrip())
            settings[key.strip()] = strings.get(quote, raw.strip())
    return settings


def host_platform() -> str:
    """This system: "windows", "macos", or "linux" for every other one. This file imports
    nothing of the kit, so the rule of tools/kit_config.py is repeated here."""
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def strip_edges(text: str) -> str:
    """Godot's String.strip_edges: spaces and control characters off both ends, and no
    other white space (a no-break space stays)."""
    start, end = 0, len(text)
    while start < end and ord(text[start]) <= 32:
        start += 1
    while end > start and ord(text[end - 1]) <= 32:
        end -= 1
    return text[start:end]


def safe_dir_name(name: str) -> str:
    """Godot's OS.get_safe_dir_name for a project name, the same on every system:
    characters a folder name cannot hold become "-", the names "." and ".." become words,
    and dots at the end are dropped."""
    safe = strip_edges(name)
    safe = {".": "dot", "..": "twodots"}.get(safe, safe)
    for invalid in ':*?"<>|/\\':
        safe = safe.replace(invalid, "-")
    return safe.rstrip(".")


def safe_dir_path(name: str) -> str:
    """Godot's OS.get_safe_dir_name for a name that may hold folders (custom_user_dir_name):
    slashes stay, and ".." becomes "-" like the other characters, so the folder never
    climbs out of the data folder."""
    safe = strip_edges(name.replace("\\", "/").replace("//", "/"))
    for invalid in (*':*?"<>|', ".."):
        safe = safe.replace(invalid, "-")
    return safe.rstrip(".")


def godot_data_root(platform: str, env: Mapping[str, str]) -> Path:
    """The folder Godot 4.7 keeps user data under, for a game started on `platform`
    ("windows", "linux", "macos") with the environment `env`:

      windows  %APPDATA%
      linux    $XDG_DATA_HOME when it is an absolute path, else $HOME/.local/share
      macos    $HOME/Library/Application Support   (no XDG variable is read there)

    Raises UsageError when `env` names no such folder.
    """
    if platform == "windows":
        if env.get("APPDATA"):
            return Path(env["APPDATA"])
        missing = "APPDATA is not set"
    elif platform == "macos":
        if env.get("HOME"):
            return Path(env["HOME"]) / "Library" / "Application Support"
        missing = "HOME is not set"
    else:
        if env.get("XDG_DATA_HOME", "").startswith("/"):
            return Path(env["XDG_DATA_HOME"])
        if env.get("HOME"):
            return Path(env["HOME"]) / ".local" / "share"
        # What Godot falls back on when a process has no HOME at all.
        if "HOME" not in env and env.get("XDG_CONFIG_HOME", "").startswith("/"):
            return Path(env["XDG_CONFIG_HOME"])
        missing = "XDG_DATA_HOME is not an absolute path and HOME is not set"
    raise UsageError(
        f"{missing}, so the game's user data folder cannot be found. "
        "Run this in the environment the game was started in."
    )


def user_data_folder(settings: Mapping[str, str], platform: str, env: Mapping[str, str]) -> Path:
    """Godot's OS.get_user_data_dir for a project with the [application] `settings`, run on
    `platform` with the environment `env` (godot_data_root lists what is read)."""
    root = godot_data_root(platform, env)
    shared = root / ("godot" if platform == "linux" else "Godot") / "app_userdata"

    def setting(key: str) -> str:
        # `key.windows` replaces `key` on Windows, and so on. Only the system's own
        # feature is read: other feature tags (`editor`, `debug`) are not.
        return settings.get(f"{key}.{platform}", settings.get(key, ""))

    name = safe_dir_name(setting("config/name"))
    if not name:
        # Godot gives a project without a usable name this folder, custom folder or not.
        return shared / UNNAMED_PROJECT
    if setting("config/use_custom_user_dir") == "true":
        custom = safe_dir_path(setting("config/custom_user_dir_name")) or name
        return root.joinpath(*(part for part in custom.split("/") if part))
    return shared / name


def get_user_data_path(
    project_path: Path, platform: str | None = None, env: Mapping[str, str] | None = None
) -> Path:
    """The folder Godot uses as user:// for the project at `project_path`: on this system
    and in this process's environment, unless `platform` and `env` say otherwise."""
    project_file = project_path / "project.godot"
    if not project_file.is_file():
        raise UsageError(f"no project.godot in {project_path} (use --project)")
    return user_data_folder(
        read_application_settings(project_file),
        host_platform() if platform is None else platform,
        os.environ if env is None else env,
    )


def atomic_write_json(path: Path, payload: dict) -> None:
    """Publish JSON with a same-folder rename, so the game never reads half a command."""
    for attempt in range(WRITE_ATTEMPTS):
        try:
            _write_beside_and_rename(path, payload)
            return
        except FileNotFoundError:
            # A game that is starting empties its command folder, and can take the
            # temporary file with it before the rename. A folder that is gone is not that.
            if attempt == WRITE_ATTEMPTS - 1 or not path.parent.is_dir():
                raise


def _write_beside_and_rename(path: Path, payload: dict) -> None:
    # A name of its own, known before the write: a write that fails (a full disk) leaves
    # no file. Not tempfile: in a folder that takes no new file it tries name after name
    # on Windows, for ever.
    temporary_path = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with temporary_path.open("x", encoding="utf-8") as temporary:
            json.dump(payload, temporary)
        for attempt in range(20):
            try:
                os.replace(temporary_path, path)
                break
            except PermissionError:
                # Windows: a scanner or indexer can hold a new file open for a moment.
                if attempt == 19:
                    raise
                time.sleep(0.01)
    finally:
        with suppress(FileNotFoundError):
            temporary_path.unlink()


def take_result(result_path: Path) -> dict | None:
    """The reply in a result file, removing it; None while it is absent or half-written."""
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    with suppress(OSError):
        result_path.unlink()
    return result if isinstance(result, dict) else None


def send_command(
    project_path: Path,
    action: str,
    args: dict | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    session: str | None = None,
) -> dict:
    """Send one command to the running game and return its reply.

    The reply is {"action", "id", "success", "message", "data"}, plus "errors" when the
    engine logged any while the command ran. Raises NoResponseError when none arrives within
    `timeout` seconds; NoMailboxError, at once, when no game has made the session's mailbox;
    UsageError when the mailbox cannot be written.

    The command and its reply are files of their own, named by a fresh id, so clients that
    send at the same time never read each other's replies.
    """
    paths = get_mailbox_paths(get_user_data_path(project_path), session)
    if not paths["root"].is_dir():
        # The game makes its mailbox when it starts. One made here would stay behind for
        # every session nobody uses, and in the wrong place when the environment is wrong.
        raise NoMailboxError(
            f"no game has run with {SESSION_ENV}={_describe_session(session)} here: its "
            f"mailbox would be {paths['root']}, and that folder does not exist. Is the game "
            "a debug build with the DevTools autoload, started in this environment?"
        )
    command_id = new_command_id()
    command_path = paths["commands"] / f"{command_id}.json"
    result_path = paths["results"] / f"{command_id}.json"
    try:
        paths["commands"].mkdir(exist_ok=True)
        paths["results"].mkdir(exist_ok=True)
        atomic_write_json(command_path, {"action": action, "args": args or {}, "id": command_id})
    except OSError as error:
        raise UsageError(
            f"cannot write the mailbox {paths['root']}: {error.strerror or error}"
        ) from error

    deadline = time.monotonic() + timeout
    while True:
        result = take_result(result_path)
        if result is not None:
            return result
        if time.monotonic() >= deadline:
            break
        time.sleep(POLL_INTERVAL_SECONDS)

    with suppress(OSError):
        command_path.unlink()  # do not let a game that starts later run a stale command
    raise NoResponseError(
        f"no reply to '{action}' after {timeout:g}s. Is the game running as a debug build "
        f"with the DevTools autoload, and with {SESSION_ENV}={_describe_session(session)}? "
        f"Its mailbox would be {paths['root']}"
    )


def _describe_session(session: str | None) -> str:
    active = _active_session if session is None else session
    return repr(sanitize_session_name(active)) if active else "unset"


def finish(result: dict, args: argparse.Namespace, show: Callable[[dict], None]) -> int:
    """Print a reply (as JSON with --json, else with `show`) and return the exit code."""
    succeeded = bool(result.get("success"))
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
        return EXIT_OK if succeeded else EXIT_FAILED
    if succeeded:
        show(result)
    else:
        print(f"Failed: {result.get('message', 'unknown error')}", file=sys.stderr)
    print_engine_errors(result)
    return EXIT_OK if succeeded else EXIT_FAILED


def print_engine_errors(result: dict) -> None:
    """The errors the engine logged while the command ran, to stderr."""
    errors = result.get("errors") or []
    if errors:
        print(f"Engine errors while the command ran ({len(errors)}):", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)


def print_error_count(data: dict) -> None:
    """A note to stderr when the game has logged errors since it started."""
    count = data.get("errors") or 0
    if count:
        print(
            f"Warning: the game has logged {count} error(s) since it started; "
            "see `logs --category error`",
            file=sys.stderr,
        )


def print_data(result: dict) -> None:
    print(json.dumps(result.get("data"), indent=2))


def describe_game(data: dict) -> str:
    """One line that tells one running game from another."""
    session = data.get("session") or "none"
    mutation = "on" if data.get("mutation_enabled") else "off"
    return (
        f"{data.get('project', '?')} (pid {data.get('pid', '?')}, session {session}, "
        f"Godot {data.get('godot', '?')}, mutation {mutation})"
    )


def cmd_ping(args: argparse.Namespace, project_path: Path) -> int:
    """Check that the game answers."""
    result = send_command(project_path, "ping", timeout=5.0)

    def show(reply: dict) -> None:
        print(f"DevTools is running: {describe_game(reply['data'])}")
        print(f"User data: {reply['data'].get('user_dir', '?')}")
        if reply["data"].get("screenshots"):
            print(f"Screenshots: {reply['data']['screenshots']}")
        print_error_count(reply["data"])

    return finish(result, args, show)


def wait_for_game(project_path: Path, timeout: float) -> dict:
    """Ping until the game answers, and return its reply. Raises NoResponseError when it
    has not within `timeout` seconds: a game that is still starting and one that died while
    starting look the same from here."""
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            mailbox = get_mailbox_paths(get_user_data_path(project_path))["root"]
            raise NoResponseError(
                f"the game did not answer within {timeout:g}s "
                f"({SESSION_ENV}={_describe_session(None)}, mailbox {mailbox}). "
                "If it was started, its output says why"
            )
        try:
            return send_command(project_path, "ping", timeout=min(WAIT_ATTEMPT_SECONDS, remaining))
        except NoMailboxError:
            time.sleep(min(POLL_INTERVAL_SECONDS, remaining))  # the game makes it at start
        except NoResponseError:
            continue


def cmd_wait(args: argparse.Namespace, project_path: Path) -> int:
    """Poll until the game answers a ping."""
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise UsageError("--timeout must be a positive number")
    result = wait_for_game(project_path, args.timeout)

    def show(reply: dict) -> None:
        print(f"DevTools is ready: {describe_game(reply['data'])}")
        print_error_count(reply["data"])

    return finish(result, args, show)


def cmd_screenshot(args: argparse.Namespace, project_path: Path) -> int:
    """Capture the game viewport to a PNG."""
    command_args = {"filename": args.filename} if args.filename else {}
    result = send_command(project_path, "screenshot", command_args)

    def show(reply: dict) -> None:
        size = reply["data"]["size"]
        print(f"Screenshot saved: {reply['data']['path']}")
        print(f"Size: {size['width']}x{size['height']}")

    return finish(result, args, show)


def cmd_validate(args: argparse.Namespace, project_path: Path) -> int:
    """Validate one scene."""
    result = send_command(
        project_path, "validate_scene", {"path": args.scene, "strict": args.strict}
    )
    code = finish_validation(result, args)
    warn_of_logged_errors(args, project_path)
    return code


def cmd_validate_all(args: argparse.Namespace, project_path: Path) -> int:
    """Validate every scene of the project."""
    result = send_command(
        project_path, "validate_all_scenes", {"strict": args.strict}, timeout=120.0
    )
    code = finish_validation(result, args)
    warn_of_logged_errors(args, project_path)
    return code


def warn_of_logged_errors(args: argparse.Namespace, project_path: Path) -> None:
    """After a validation, the note `ping` gives when the game has logged errors.

    A scene is valid when its own scripts attach. A script it only uses (by class name)
    may not compile and the scene still passes: the game's error count is where that shows.
    """
    if getattr(args, "json", False):
        return
    try:
        game = send_command(project_path, "ping", timeout=5.0)
    except NoResponseError:
        return
    data = game.get("data")
    if isinstance(data, dict):
        print_error_count(data)


def finish_validation(result: dict, args: argparse.Namespace) -> int:
    """Print a validation reply with its issues; failures go to stdout with the rest.

    Errors fail the validation; warnings only with --strict, and are printed either way.
    """
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
        return EXIT_OK if result.get("success") else EXIT_FAILED
    data = result.get("data") or {}
    print(("[OK] " if result.get("success") else "[FAIL] ") + str(result.get("message", "")))
    by_scene = data.get("issues") or {}
    labels = {"error": "ERROR", "warning": "WARN", "info": "INFO"}
    for scene, scene_issues in by_scene.items():
        if scene_issues:
            print(f"\n{scene}:")
        for issue in scene_issues:
            label = labels.get(issue.get("severity"), "???")
            print(f"  [{label}] {issue.get('code')}: {issue.get('message')}")
    print_engine_errors(result)
    return EXIT_OK if result.get("success") else EXIT_FAILED


def cmd_scene_tree(args: argparse.Namespace, project_path: Path) -> int:
    """Print the current scene's node tree."""
    result = send_command(project_path, "scene_tree", {"depth": args.depth})
    return finish(result, args, print_data)


def cmd_performance(args: argparse.Namespace, project_path: Path) -> int:
    """Print frame, memory and object counters."""
    result = send_command(project_path, "performance")

    def show(reply: dict) -> None:
        data = reply["data"]
        rows = (
            ("FPS", "fps", "{:.1f}"),
            ("Frame time", "frame_time_ms", "{:.2f} ms"),
            ("Process", "process_ms", "{:.2f} ms"),
            ("Physics process", "physics_process_ms", "{:.2f} ms"),
            ("Render CPU", "render_cpu_ms", "{:.2f} ms"),
            ("Render GPU", "render_gpu_ms", "{:.2f} ms"),
            ("Physics ticks/s", "physics_fps", "{:.0f}"),
            ("Max FPS", "max_fps", "{:.0f}"),
            ("VSync mode", "vsync_mode", "{:.0f}"),
            ("Draw calls", "draw_calls", "{:.0f}"),
            ("Static memory", "static_memory_mb", "{:.1f} MB"),
            ("Video memory", "video_memory_mb", "{:.1f} MB"),
            ("Objects", "objects", "{:.0f}"),
            ("Nodes", "nodes", "{:.0f}"),
            ("Orphan nodes", "orphan_nodes", "{:.0f}"),
            ("Physics 2D active", "physics_2d_active_objects", "{:.0f}"),
            ("Physics 3D active", "physics_3d_active_objects", "{:.0f}"),
        )
        for label, key, pattern in rows:
            if isinstance(data.get(key), int | float):
                print(f"{label + ':':<19}{pattern.format(data[key])}")

    return finish(result, args, show)


def cmd_get_state(args: argparse.Namespace, project_path: Path) -> int:
    """Print a node's properties: the ones it stores, or exactly those --properties names."""
    payload: dict[str, object] = {"node_path": args.node or ""}
    if getattr(args, "properties", None):
        names = (name.strip() for name in args.properties.split(","))
        payload["properties"] = [name for name in names if name]
    result = send_command(project_path, "get_state", payload)
    return finish(result, args, print_data)


def parse_value(raw: str) -> object:
    """A command-line value: JSON when it parses (5, true, [1, 2], {"x": 1}), else text."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def cmd_set_state(args: argparse.Namespace, project_path: Path) -> int:
    """Set a node property (needs devtools/allow_mutation)."""
    result = send_command(
        project_path,
        "set_state",
        {"node_path": args.node, "property": args.property, "value": parse_value(args.value)},
    )

    def show(reply: dict) -> None:
        value = json.dumps((reply.get("data") or {}).get("value"))
        # Named the way a NodePath names a property: "Player:position".
        print(f"{args.node}:{args.property} = {value}")

    return finish(result, args, show)


def cmd_run_method(args: argparse.Namespace, project_path: Path) -> int:
    """Call a method on a node (needs devtools/allow_mutation)."""
    method_args: object = []
    if args.args:
        try:
            method_args = json.loads(args.args)
        except json.JSONDecodeError as error:
            raise UsageError(f"--args is not valid JSON: {error}") from error
        if not isinstance(method_args, list):
            raise UsageError("--args must be a JSON array, for example '[25, \"name\"]'")
    result = send_command(
        project_path,
        "run_method",
        {"node_path": args.node, "method": args.method, "args": method_args},
    )
    return finish(
        result,
        args,
        lambda reply: print(f"Result: {json.dumps((reply.get('data') or {}).get('result'))}"),
    )


def parse_pairs(pairs: list[str]) -> dict:
    """key=value arguments as a dict; values are JSON when they parse, else text."""
    parsed: dict = {}
    for pair in pairs:
        key, separator, raw = pair.partition("=")
        if not separator or not key:
            raise UsageError(f"expected key=value, got {pair!r}")
        parsed[key] = parse_value(raw)
    return parsed


def cmd_call(args: argparse.Namespace, project_path: Path) -> int:
    """Send any command by name: one the game registered, or a built-in."""
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise UsageError("--timeout must be a positive number")
    result = send_command(project_path, args.action, parse_pairs(args.pairs), timeout=args.timeout)

    def show(reply: dict) -> None:
        if reply.get("data") is not None:
            print_data(reply)
        if reply.get("message"):
            print(reply["message"])

    return finish(result, args, show)


def lines_from_end(path: Path) -> Iterator[str]:
    """The non-empty lines of a text file, last line first, read a block at a time."""
    with path.open("rb") as file:
        position = file.seek(0, os.SEEK_END)
        rest = b""
        while position > 0:
            size = min(LOG_BLOCK_BYTES, position)
            position -= size
            file.seek(position)
            # The first piece may be the end of a line that starts in the block before.
            rest, *lines = (file.read(size) + rest).split(b"\n")
            for line in reversed(lines):
                if line.strip():
                    yield line.decode("utf-8", errors="replace").rstrip("\r")
        if rest.strip():
            yield rest.decode("utf-8", errors="replace").rstrip("\r")


def read_log(
    log_path: Path, tail: int | None = None, category: str | None = None
) -> list[tuple[str, dict | None]]:
    """Log rows as (line, parsed row or None), oldest first.

    `tail` keeps the last rows and `category` the rows of one category; with a tail only the
    end of the file is read, however long the log has grown.
    """
    rows: list[tuple[str, dict | None]] = []
    for line in lines_from_end(log_path):
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            parsed = None
        row = parsed if isinstance(parsed, dict) else None
        if category and (row is None or row.get("category") != category):
            continue
        rows.append((line, row))
        if tail is not None and len(rows) >= tail:
            break
    rows.reverse()
    return rows


def cmd_logs(args: argparse.Namespace, project_path: Path) -> int:
    """Print the DevTools log of this session (works without the game running)."""
    if args.tail is not None and args.tail < 1:
        raise UsageError("--tail must be 1 or more")
    log_path = get_mailbox_paths(get_user_data_path(project_path))["log"]
    if not log_path.exists():
        print(f"No log at {log_path}", file=sys.stderr)
        return EXIT_FAILED

    rows = read_log(log_path, args.tail, args.category)
    for line, entry in rows:
        if entry is None or getattr(args, "json", False):
            print(line)
            continue
        stamp = time.strftime("%H:%M:%S", time.localtime(entry.get("timestamp", 0)))
        # A command the game dropped: the row's data says which file and why.
        data = entry.get("data")
        reason = f": {data['error']}" if isinstance(data, dict) and data.get("error") else ""
        print(f"[{stamp}] [{entry.get('category')}] {entry.get('message')}{reason}")
    if not rows:
        # Nothing printed must not read as "nothing happened": say what was looked at.
        what = f"'{args.category}' rows" if args.category else "rows"
        print(f"No {what} in {log_path}", file=sys.stderr)
    return EXIT_OK


def cmd_quit(args: argparse.Namespace, project_path: Path) -> int:
    """Ask the game to quit."""
    result = send_command(project_path, "quit", {"exit_code": args.exit_code}, timeout=5.0)

    def show(reply: dict) -> None:
        pid = (reply.get("data") or {}).get("pid", "?")
        print(f"Quit accepted; the game (pid {pid}) is closing")

    return finish(result, args, show)


def check_strength(strength: float | None) -> None:
    if strength is not None and (not math.isfinite(strength) or not 0.0 <= strength <= 1.0):
        raise UsageError("--strength must be between 0.0 and 1.0")


def print_active_inputs(reply: dict) -> None:
    active = (reply.get("data") or {}).get("active_inputs")
    if active:
        print(f"Active inputs: {', '.join(active)}")


def cmd_input_press(args: argparse.Namespace, project_path: Path) -> int:
    """Press an action and keep it held."""
    check_strength(args.strength)
    command_args: dict = {"action": args.action}
    if args.strength is not None:
        command_args["strength"] = args.strength
    result = send_command(project_path, "input_press", command_args)

    def show(reply: dict) -> None:
        print(f"Pressed: {args.action}")
        print_active_inputs(reply)

    return finish(result, args, show)


def cmd_input_release(args: argparse.Namespace, project_path: Path) -> int:
    """Release a held action."""
    result = send_command(project_path, "input_release", {"action": args.action})

    def show(reply: dict) -> None:
        print(f"Released: {args.action}")
        print_active_inputs(reply)

    return finish(result, args, show)


def cmd_input_tap(args: argparse.Namespace, project_path: Path) -> int:
    """Press an action, then release it."""
    if not math.isfinite(args.hold) or args.hold < 0.0:
        raise UsageError("--hold must be zero or a positive number")
    check_strength(args.strength)
    command_args: dict = {"action": args.action}
    if args.hold:
        command_args["hold_seconds"] = args.hold
    if args.strength is not None:
        command_args["strength"] = args.strength
    result = send_command(project_path, "input_tap", command_args)
    hold_note = f" (hold: {args.hold:g}s)" if args.hold else ""
    return finish(result, args, lambda _reply: print(f"Tapped: {args.action}{hold_note}"))


def cmd_input_clear(args: argparse.Namespace, project_path: Path) -> int:
    """Release every action DevTools holds. It closes every run of the loop, also after
    the game died: it waits as long as `ping` and `quit`."""
    result = send_command(project_path, "input_clear", timeout=5.0)

    def show(reply: dict) -> None:
        cleared = (reply.get("data") or {}).get("cleared_actions") or []
        if cleared:
            print(f"Cleared {len(cleared)} inputs: {', '.join(cleared)}")
        else:
            print("No active inputs to clear")

    return finish(result, args, show)


def cmd_input_list(args: argparse.Namespace, project_path: Path) -> int:
    """List the project's input actions."""
    result = send_command(project_path, "input_actions", {"include_builtin": args.all})

    def show(reply: dict) -> None:
        actions = (reply.get("data") or {}).get("actions") or []
        print(f"Actions ({len(actions)}):")
        for action in actions:
            pressed = " [PRESSED]" if action.get("is_pressed") else ""
            events = ", ".join(action.get("events", [])) or "(no events)"
            print(f"  {action['name']}{pressed}: {events}")

    return finish(result, args, show)


def read_json_object(path: Path, what: str) -> dict:
    """A JSON file that holds one object. Raises UsageError when it does not."""
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise UsageError(f"cannot read {what} file: {error}") from error
    except json.JSONDecodeError as error:
        raise UsageError(f"{what} file is not valid JSON: {error}") from error
    if not isinstance(held, dict):
        raise UsageError(f"the {what} root must be a JSON object")
    return held


def load_sequence(path: Path) -> dict:
    """A sequence file: {"description"?, "steps": [...]}."""
    sequence = read_json_object(path, "sequence")
    steps = sequence.get("steps")
    if not isinstance(steps, list) or not steps:
        raise UsageError("the sequence needs a non-empty 'steps' array")
    return sequence


def _wait_for_result(
    what: str,
    started_id: str,
    timeout: float,
    terminal: frozenset[str],
    ask: Callable[[float], dict],
) -> dict:
    """Poll a started sequence or schedule (`what`) until the game reports that it ended,
    with one of the `terminal` statuses. `ask(seconds)` sends its status command: each
    caller names its own, so every command this client sends stands in it as a literal
    (tools/tests/test_devtools_commands.py reads them)."""
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise NoResponseError(f"{what} {started_id} did not finish within {timeout:g}s")
        result = ask(max(0.1, min(5.0, remaining)))
        data = result.get("data")
        if not isinstance(data, dict) or data.get(f"{what}_id") != started_id:
            raise RuntimeError(f"invalid status reply for {what} {started_id}")
        status = data.get("status")
        if status in terminal:
            return result
        if status != SEQUENCE_STATUS_RUNNING:
            raise RuntimeError(f"unknown status for {what} {started_id}: {status!r}")
        time.sleep(SEQUENCE_POLL_INTERVAL_SECONDS)


def _cleanup_after_failure(
    project_path: Path, action: str, could_not: str, args: dict | None = None
) -> None:
    """Send the command that releases what a failed run held; never hides the failure."""
    try:
        result = send_command(project_path, action, args, timeout=5.0)
    except Exception as error:  # cleanup must not replace the real failure
        print(f"Warning: could not {could_not}: {error}", file=sys.stderr)
        return
    if not result.get("success", False):
        message = result.get("message", "unknown error")
        print(f"Warning: could not {could_not}: {message}", file=sys.stderr)


def wait_for_sequence_result(project_path: Path, sequence_id: str, timeout: float) -> dict:
    """Poll a started sequence until the game reports how it ended."""

    def ask(seconds: float) -> dict:
        asked = {"sequence_id": sequence_id}
        return send_command(project_path, "input_sequence_status", asked, timeout=seconds)

    return _wait_for_result("sequence", sequence_id, timeout, SEQUENCE_TERMINAL_STATUSES, ask)


def clear_inputs_after_sequence_failure(project_path: Path) -> None:
    """Release held inputs after a failed sequence; never hides the failure itself."""
    _cleanup_after_failure(project_path, "input_clear", "clear simulated inputs")


def sequence_screenshots(outcome: dict, written: bool = True) -> list[str]:
    """The files the `screenshot` steps of a finished sequence wrote, in step order; with
    `written` false, the files they could not write. The game marks such a step "error"."""
    paths: list[str] = []
    for row in outcome.get("results") or []:
        if not isinstance(row, dict) or row.get("type") != "screenshot":
            continue
        result = row.get("result")
        path = result.get("path") if isinstance(result, dict) else None
        if path and (row.get("status") == "ok") == written:
            paths.append(str(path))
    return paths


def cmd_input_sequence(args: argparse.Namespace, project_path: Path) -> int:
    """Run an input sequence from a JSON file and wait for its result."""
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise UsageError("--timeout must be a positive number")
    sequence = load_sequence(Path(args.file))
    steps = sequence["steps"]
    as_json = getattr(args, "json", False)
    if not as_json:
        if sequence.get("description"):
            print(f"Sequence: {sequence['description']}")
        print(f"Running {len(steps)} steps...")

    try:
        started = send_command(
            project_path, "input_sequence", {"steps": steps, "timeout": args.timeout}
        )
        if not started.get("success", False):
            raise RuntimeError(started.get("message", "the sequence did not start"))
        data = started.get("data")
        sequence_id = data.get("sequence_id") if isinstance(data, dict) else None
        if not isinstance(sequence_id, str) or not sequence_id:
            raise RuntimeError("the game returned no sequence id")
        try:
            # The game enforces `timeout`; the margin covers its screenshots and this polling.
            result = wait_for_sequence_result(
                project_path, sequence_id, timeout=args.timeout + 15.0
            )
        except UsageError:
            # The mailbox took no status command, and the sequence goes on in the game.
            clear_inputs_after_sequence_failure(project_path)
            raise
    except NoMailboxError:
        raise  # nothing was sent, so nothing is held
    except NoResponseError:
        clear_inputs_after_sequence_failure(project_path)
        raise
    except RuntimeError as error:
        clear_inputs_after_sequence_failure(project_path)
        print(f"Failed: {error}", file=sys.stderr)
        return EXIT_FAILED

    outcome = result.get("data") or {}
    passed = bool(result.get("success")) and outcome.get("status") == "passed"
    if not passed:
        clear_inputs_after_sequence_failure(project_path)
    if as_json:
        print(json.dumps(result, indent=2))
        return EXIT_OK if passed else EXIT_FAILED
    # Also after a failure: the captures taken before the failing step are there to open.
    for path in sequence_screenshots(outcome):
        print(f"Screenshot saved: {path}")
    for path in sequence_screenshots(outcome, written=False):
        print(f"Screenshot not written: {path}", file=sys.stderr)
    if passed:
        print(f"Sequence passed: {outcome.get('completed_steps', 0)}/{len(steps)} steps")
    else:
        print(f"Failed: {result.get('message', 'the sequence failed')}", file=sys.stderr)
    return EXIT_OK if passed else EXIT_FAILED


def parse_reads(reads: list[str] | None) -> dict:
    """`--read <node>:<property>[,<property>...]` arguments as the "capture" of a
    snapshot: {"nodes": [{"node", "properties"}]}, or {} for none. The node ends at the
    first colon, so a property may be indexed (`Player:position:x`)."""
    nodes = []
    for read in reads or []:
        node, separator, names = read.partition(":")
        properties = [name.strip() for name in names.split(",") if name.strip()]
        if not separator or not properties:
            raise UsageError(f"--read takes <node>:<property>[,<property>...], got {read!r}")
        nodes.append({"node": node, "properties": properties})
    return {"nodes": nodes} if nodes else {}


def cmd_capabilities(args: argparse.Namespace, project_path: Path) -> int:
    """Print what this game and build support; fail unless every --require name is on."""
    required = [name.strip() for name in (args.require or "").split(",") if name.strip()]
    result = send_command(project_path, "capabilities", {"require": required})

    def show(reply: dict) -> None:
        data = reply["data"]
        for group in ("clocks", "features"):
            for name, supported in data[group].items():
                why = data["unsupported"].get(name, "")
                print(f"{name:<22}{'yes' if supported else 'no':<5}{why}".rstrip())

    return finish(result, args, show)


def cmd_snapshot(args: argparse.Namespace, project_path: Path) -> int:
    """Print the game as it is now: clocks, the game's own state, named node properties."""
    result = send_command(project_path, "snapshot", {"capture": parse_reads(args.read)})
    return finish(result, args, print_data)


def cmd_events(args: argparse.Namespace, project_path: Path) -> int:
    """Print the game events after a cursor."""
    result = send_command(project_path, "events", {"after": args.after, "limit": args.limit})

    def show(reply: dict) -> None:
        data = reply["data"]
        for event in data["events"]:
            print(f"{event['sequence']:>6}  {event['kind']}  {json.dumps(event['data'])}")
        print(f"Cursor: {data['cursor']} (newest {data['newest']})")
        if data["gap"]:
            print(
                f"Warning: {data['dropped']} older event(s) are gone: the game keeps the "
                f"newest only, from {data['oldest']} on",
                file=sys.stderr,
            )

    return finish(result, args, show)


def trace_setup(args: argparse.Namespace) -> dict:
    """What `trace-start` sends: the --setup file, with the flags given laid over it."""
    setup = read_json_object(Path(args.setup), "setup") if args.setup else {}
    if args.clock:
        setup["clock"] = args.clock
    if args.every is not None:
        setup["every"] = args.every
    if args.fixture:
        setup["fixture"] = [{"action": name} for name in args.fixture]
    capture = parse_reads(args.read)
    if capture:
        setup["capture"] = capture
    return setup


def cmd_trace_start(args: argparse.Namespace, project_path: Path) -> int:
    """Start recording the inputs DevTools sends, with a snapshot every few steps."""
    result = send_command(project_path, "trace_start", trace_setup(args))
    return finish(result, args, lambda reply: print(reply["message"]))


def artifact_file(project_path: Path, given: str | None, default_name: str) -> Path:
    """Where a command writes a file of its own: under the project's artifacts/ folder,
    which git ignores and Godot does not scan. Raises UsageError for any other place:
    a pre-approved command must not be able to write wherever its arguments say. The
    place is where the links on the way lead, for the default name as for a given one."""
    artifacts = (project_path / "artifacts").resolve()
    named = project_path / given if given else artifacts / TRACE_FOLDER / default_name
    target = named.resolve()
    if artifacts not in target.parents:
        if given:
            raise UsageError(f"--output must name a file under {artifacts}, got {given}")
        raise UsageError(
            f"{named.parent} leads out of {artifacts}, to {target.parent}: nothing is saved there"
        )
    return target


def trace_file_name() -> str:
    """The name a saved trace gets when none is given: the UTC time, then a random tail,
    so that two sessions that stop in the same second do not name the same file."""
    stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    return f"trace_{stamp}_{uuid.uuid4().hex[:8]}.json"


def write_trace(target: Path, text: str, replace: bool) -> Path:
    """Save a trace and return its file. With `replace` the caller named the file, and
    what is there goes. Without, the file is a new one: when `target` exists already,
    the trace takes another default name beside it."""
    if replace:
        target.write_text(text, encoding="utf-8", newline="\n")
        return target
    while True:
        try:
            with target.open("x", encoding="utf-8", newline="\n") as file:
                file.write(text)
            return target
        except FileExistsError:
            target = target.with_name(trace_file_name())


def addon_digest(project_path: Path) -> str:
    """One SHA-256 over the DevTools scripts of the project: a trace says which addon
    recorded it."""
    digest = hashlib.sha256()
    for script in sorted((project_path / "addons" / "agent_devtools").glob("*.gd")):
        digest.update(script.name.encode("utf-8") + b"\0" + script.read_bytes())
    return digest.hexdigest()


def cmd_trace_stop(args: argparse.Namespace, project_path: Path) -> int:
    """Stop the recording and save the trace under artifacts/. The game lets go of a
    recording when it answers, so a trace that cannot be saved is printed whole to stdout
    (with --json: the reply that holds it) before the UsageError that says why."""
    target = artifact_file(project_path, args.output, trace_file_name())
    result = send_command(project_path, "trace_stop")
    trace = result.get("data")
    if result.get("success") and isinstance(trace, dict):
        try:
            trace["addon_sha256"] = addon_digest(project_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            (project_path / "artifacts" / ".gdignore").touch()
            text = json.dumps(trace, indent=2) + "\n"
            target = write_trace(target, text, replace=bool(args.output))
        except OSError as error:
            # What this process read of the reply is the one copy of the recording left.
            print(json.dumps(result if getattr(args, "json", False) else trace, indent=2))
            raise UsageError(
                f"cannot save the trace to {target}: {error.strerror or error}: the "
                "recording is stopped and the game holds it no more. The whole trace was "
                "printed to stdout"
            ) from error

    def show(reply: dict) -> None:
        print(f"Trace saved: {target}")
        print(reply["message"])
        if trace.get("truncated"):
            print("Warning: the recording filled up; the trace is cut short", file=sys.stderr)
        if trace.get("changed_after_last_step"):
            print(
                "Warning: the state changed after the last recorded step and no step followed: "
                "a replay refuses this trace",
                file=sys.stderr,
            )
        if trace.get("mid_step_inputs"):
            print(
                f"Warning: {trace['mid_step_inputs']} input(s) arrived in the middle of a "
                "step: a replay cannot repeat those exactly",
                file=sys.stderr,
            )

    return finish(result, args, show)


def wait_for_schedule_result(project_path: Path, schedule_id: str, timeout: float) -> dict:
    """Poll a started schedule until the game reports how it ended."""

    def ask(seconds: float) -> dict:
        asked = {"schedule_id": schedule_id}
        return send_command(project_path, "input_schedule_status", asked, timeout=seconds)

    return _wait_for_result("schedule", schedule_id, timeout, SCHEDULE_TERMINAL_STATUSES, ask)


def cancel_schedule_after_failure(project_path: Path, schedule_id: str | None = None) -> None:
    """End a schedule the client gave up on and release what it held; never hides the
    failure itself. `schedule_id` names it: by now it may be over and another client's
    may run, which the game then leaves alone. `run_schedule` always names one, the id
    it chose before the start. Without one the game ends whichever runs."""
    named = {"schedule_id": schedule_id} if schedule_id else None
    _cleanup_after_failure(project_path, "input_schedule_cancel", "cancel the schedule", named)


def run_schedule(project_path: Path, schedule: dict, timeout: float) -> dict:
    """Start a tick schedule and wait for the game's verdict on it: the reply of the last
    input_schedule_status, or of input_schedule when it did not start. A schedule that
    cannot be followed to its end is cancelled, which releases what it held. Raises
    NoResponseError when the game stops answering, RuntimeError for a reply that makes
    no sense, UsageError when the mailbox cannot be written."""
    # Chosen here, so the schedule has a name even when the reply to its start is lost: the
    # cancel after that names it, and ends no schedule another client started.
    chosen = uuid.uuid4().hex[:16]
    try:
        # The game answers once the fixture ran, and counts `timeout` from before it: the
        # start may take as long as the schedule may, and never less than another command.
        started = send_command(
            project_path,
            "input_schedule",
            {**schedule, "timeout": timeout, "schedule_id": chosen},
            timeout=max(timeout, DEFAULT_TIMEOUT_SECONDS),
        )
    except NoMailboxError:
        raise  # nothing was sent, so nothing is held
    except NoResponseError:
        # The game may have taken the command and still be in the fixture.
        cancel_schedule_after_failure(project_path, chosen)
        raise
    data = started.get("data")
    schedule_id = data.get("schedule_id") if isinstance(data, dict) else None
    if not started.get("success", False) or not isinstance(schedule_id, str):
        return started
    try:
        # The game enforces `timeout`; the margin covers this polling.
        return wait_for_schedule_result(project_path, schedule_id, timeout=timeout + 15.0)
    except (NoResponseError, RuntimeError, UsageError):
        cancel_schedule_after_failure(project_path, schedule_id)
        raise


def cmd_input_schedule(args: argparse.Namespace, project_path: Path) -> int:
    """Run a tick schedule from a JSON file and wait for its result."""
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise UsageError("--timeout must be a positive number")
    schedule = read_json_object(Path(args.file), "schedule")
    schedule.pop("description", None)
    try:
        result = run_schedule(project_path, schedule, args.timeout)
    except RuntimeError as error:
        print(f"Failed: {error}", file=sys.stderr)
        return EXIT_FAILED

    def show(reply: dict) -> None:
        outcome = reply["data"]
        begin, end, clock = outcome["begin"], outcome["end"], outcome["clock"]
        print(
            f"Schedule passed: {outcome['completed_ticks']} step(s) on {clock} "
            f"({begin[clock]} to {end[clock]}), {len(outcome['sent'])} input(s), "
            f"{len(outcome['checkpoints'])} checkpoint(s)"
        )
        for checkpoint in outcome["checkpoints"]:
            print(f"  tick {checkpoint['tick']:>5}  {checkpoint['snapshot'].get('digest', '')}")

    return finish(result, args, show)


def cmd_input_cancel(args: argparse.Namespace, project_path: Path) -> int:
    """End the running tick schedule and release every action DevTools holds."""
    result = send_command(project_path, "input_schedule_cancel", timeout=5.0)
    return finish(result, args, lambda reply: print(reply["message"]))


def add_global_options(parser: argparse.ArgumentParser, top_level: bool = False) -> None:
    """--session and --json: accepted before the command and after it. --project: before
    it only.

    Every command parser carries the first two. There they have no default, so an option
    given before the command is not overwritten by the absence of one after it. --project
    names whose game is driven: an agent's allow rule that fixes the command
    (`devtools.py ping *`) cannot hold it, so a pre-approved call reaches this project's
    game and no other.
    """

    def default(value: object) -> object:
        return value if top_level else argparse.SUPPRESS

    if top_level:
        parser.add_argument(
            "--project", "-p", default=str(DEFAULT_PROJECT), help="Godot project folder"
        )
    parser.add_argument(
        "--session",
        default=default(os.environ.get(SESSION_ENV, "")),
        help=f"mailbox session (default: ${SESSION_ENV})",
    )
    parser.add_argument(
        "--json", action="store_true", default=default(False), help="print the reply as JSON"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Drive a running Godot debug build through the DevTools autoload.",
        epilog="Exit codes: 0 ok, 1 the command failed, 2 bad usage, 3 no answer from the game.",
    )
    add_global_options(parser, top_level=True)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler: Callable, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text)
        command.set_defaults(func=handler)
        add_global_options(command)
        return command

    add("ping", cmd_ping, "check that the game answers")
    command = add("wait", cmd_wait, "poll until the game answers")
    command.add_argument("--timeout", type=float, default=60.0, help="seconds (default 60)")
    command = add("screenshot", cmd_screenshot, "capture the viewport to a PNG")
    command.add_argument("--filename", "-f", help="file name in <user data>/screenshots/")
    command = add("scene-tree", cmd_scene_tree, "print the scene's node tree")
    command.add_argument("--depth", "-d", type=int, default=10, help="levels (default 10)")
    command = add("get-state", cmd_get_state, "print a node's properties")
    command.add_argument("--node", "-n", help="node path (default: the scene root)")
    command.add_argument(
        "--properties",
        help='only these, comma-separated; any property, also "global_position" or "position:x"',
    )
    command = add("set-state", cmd_set_state, "set a node property (needs allow_mutation)")
    command.add_argument("--node", "-n", required=True, help="node path")
    command.add_argument("--property", required=True, help='property, may be "position:x"')
    command.add_argument("--value", required=True, help='JSON or text, e.g. 5 or {"x":1,"y":2}')
    command = add("run-method", cmd_run_method, "call a node method (needs allow_mutation)")
    command.add_argument("--node", "-n", required=True, help="node path")
    command.add_argument("--method", "-m", required=True, help="method name")
    command.add_argument("--args", "-a", help="arguments as a JSON array")
    add("performance", cmd_performance, "print frame, memory and object counters")
    command = add("validate", cmd_validate, "validate one scene")
    command.add_argument("--scene", "-s", required=True, help="scene path (res://...)")
    command.add_argument("--strict", action="store_true", help="warnings fail too")
    command = add("validate-all", cmd_validate_all, "validate every scene of the project")
    command.add_argument("--strict", action="store_true", help="warnings fail too")
    command = add("call", cmd_call, "send any command, e.g. one the game registered")
    command.add_argument("action", help="command name")
    command.add_argument("pairs", nargs="*", metavar="key=value", help="arguments; JSON values")
    command.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    command = add("logs", cmd_logs, "print the DevTools log")
    command.add_argument("--tail", "-t", type=int, help="only the last N rows")
    command.add_argument("--category", "-c", help="only this category")
    command = add("quit", cmd_quit, "ask the game to quit")
    command.add_argument("--exit-code", type=int, default=0, help="the game's exit code")
    read_help = "also read <node>:<property>[,<property>...]; may be repeated"
    command = add("capabilities", cmd_capabilities, "print what this game and build support")
    command.add_argument("--require", help="fail unless these are supported, comma-separated")
    command = add("snapshot", cmd_snapshot, "print the clocks and the game's state")
    command.add_argument("--read", action="append", metavar="NODE:PROPS", help=read_help)
    command = add("events", cmd_events, "print the game events after a cursor")
    command.add_argument("--after", type=int, default=0, help="a cursor (default 0: all kept)")
    command.add_argument("--limit", type=int, default=256, help="at most this many (256)")
    command = add("trace-start", cmd_trace_start, "start recording inputs and snapshots")
    command.add_argument("--setup", help="a JSON file: clock, fixture, capture, every")
    command.add_argument("--clock", help="active_tick (default), physics_tick or game_tick")
    command.add_argument("--every", type=int, help="snapshot every N steps (default: none)")
    command.add_argument(
        "--fixture", action="append", metavar="COMMAND", help="run this command first; repeatable"
    )
    command.add_argument("--read", action="append", metavar="NODE:PROPS", help=read_help)
    command = add("trace-stop", cmd_trace_stop, "stop recording and save the trace")
    command.add_argument("--output", "-o", help="a file under artifacts/ (default: a new one)")

    input_parser = commands.add_parser("input", help="simulate input actions")
    add_global_options(input_parser)
    inputs = input_parser.add_subparsers(dest="input_command", required=True)

    def add_input(name: str, handler: Callable, help_text: str) -> argparse.ArgumentParser:
        command = inputs.add_parser(name, help=help_text)
        command.set_defaults(func=handler)
        add_global_options(command)
        return command

    command = add_input("press", cmd_input_press, "press an action and keep it held")
    command.add_argument("action", help="action name")
    command.add_argument("--strength", type=float, help="0.0-1.0 (default 1.0)")
    command = add_input("release", cmd_input_release, "release a held action")
    command.add_argument("action", help="action name")
    command = add_input("tap", cmd_input_tap, "press an action, then release it")
    command.add_argument("action", help="action name")
    command.add_argument("--hold", type=float, default=0.0, help="seconds held (default: a frame)")
    command.add_argument("--strength", type=float, help="0.0-1.0 (default 1.0)")
    add_input("clear", cmd_input_clear, "release every action DevTools holds")
    command = add_input("list", cmd_input_list, "list the project's input actions")
    command.add_argument("--all", "-a", action="store_true", help="include built-in ui_* actions")
    command = add_input("sequence", cmd_input_sequence, "run a sequence from a JSON file")
    command.add_argument("file", help="sequence file (see test/sequences/)")
    command.add_argument(
        "--timeout", type=float, default=60.0, help="seconds the sequence may take (default 60)"
    )
    command = add_input("schedule", cmd_input_schedule, "run a tick schedule from a JSON file")
    command.add_argument("file", help="schedule file: clock, fixture, events, checkpoints")
    command.add_argument(
        "--timeout", type=float, default=60.0, help="seconds the schedule may take (default 60)"
    )
    add_input("cancel", cmd_input_cancel, "end the running schedule, release what it held")
    return parser


def plain_output() -> None:
    """Make printing unable to fail. Piped output on Windows is encoded with a legacy code
    page: a character outside it (a log message, a project name) is written as an escape
    such as `\\u2713`. This file imports nothing of the kit, so the rule of
    tools/ci/gate_support.py is repeated here."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")


def main(argv: list[str] | None = None) -> int:
    plain_output()
    args = build_parser().parse_args(argv)
    use_session(args.session)
    try:
        return args.func(args, Path(args.project).resolve())
    except UsageError as error:
        print(f"Error: {error}", file=sys.stderr)
        return EXIT_USAGE
    except NoResponseError as error:
        print(f"No response: {error}", file=sys.stderr)
        return EXIT_NO_RESPONSE


if __name__ == "__main__":
    sys.exit(main())
