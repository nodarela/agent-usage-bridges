#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 nodarela
"""Local quota bridge: your Antigravity allowances as a T3 Code HTTP usage source.

Unofficial. Not affiliated with, endorsed by, or maintained by Google or T3 Tools Inc.

It serves http://127.0.0.1:<port>/usage with what the *official* Antigravity CLI reports:

    agy -p "/usage" --output-format json

That command returns the allowance windows without starting an agent turn (`num_turns: 0`,
every token counter at zero). No internal Google API is called, no User-Agent is spoofed, and
the reader that T3 Code retired in 0.1.13 (PR #43026) is not restored.

Guarantees, each covered by a test:
  * The CLI is invoked with an argument list and ``shell=False``, so no shell layer can turn
    ``/usage`` into a path (the Git Bash conversion that once spent a real turn).
  * Only ``/usage`` answers with turns and tokens verified at zero are published. A positive
    counter is discarded and leaves a persistent block that only ``--clear-incident`` lifts.
    An unverifiable answer applies backoff instead.
  * A missing or invalid percentage never becomes 0: the window is omitted and the label says so.
  * A failure keeps the last valid reading and marks it stale.
  * Queried on demand only, cached 60 s, exponential backoff up to 300 s.
  * No amounts and no pay-as-you-go: the CLI reports fractions, not money.

Python 3.10+, standard library only.

    python antigravity_quota_bridge.py                  # serve on 127.0.0.1:8793
    python antigravity_quota_bridge.py --self-test      # synthetic payload, no CLI
    python antigravity_quota_bridge.py --probe          # one real run, prints JSON
    python antigravity_quota_bridge.py --status         # identity and health of the listener
    python antigravity_quota_bridge.py --stop           # stop the instance started from this file
    python antigravity_quota_bridge.py --clear-incident # lift the inference block
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import http.client
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal

SERVICE_ID = "antigravity-quota-bridge/1.0"
HOST = "127.0.0.1"
DEFAULT_PORT = 8793
PORT = DEFAULT_PORT
USAGE_PATH = "/usage"
HEALTH_PATH = "/health"
STOP_PATH = "/shutdown"

CACHE_TTL_S = 60.0
STALE_AFTER_S = CACHE_TTL_S * 2
BACKOFF_MAX_S = 300.0
CLI_TIMEOUT_S = 45.0
HEALTH_TIMEOUT_S = 2.0

# The only command allowed. Declared as a list so no shell can touch it.
PRINT_FLAG = "-p"
USAGE_COMMAND = "/usage"
USAGE_ARGV = [PRINT_FLAG, USAGE_COMMAND, "--output-format", "json"]

SCRIPT_PATH = Path(os.path.abspath(__file__))

PROVIDER_INSTANCE = os.environ.get("ANTIGRAVITY_PROVIDER_INSTANCE", "antigravity")
SOURCE_LABEL = os.environ.get("ANTIGRAVITY_SOURCE_LABEL", "Antigravity \u00b7 official CLI")

STATE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "antigravity-quota"
LOG_PATH = STATE_DIR / "bridge.log"
PID_PATH = STATE_DIR / "bridge.pid.json"
TOKEN_PATH = STATE_DIR / "bridge.token"
INCIDENT_PATH = STATE_DIR / "inference-incident.json"
INCIDENT_ERROR = "blocked after an inference incident (run --clear-incident)"

WINDOW_KINDS = {"5h": "session", "weekly": "weekly", "monthly": "monthly", "daily": "other"}
WINDOW_LABELS = {"5h": "5 h", "weekly": "Weekly", "monthly": "Monthly", "daily": "Daily"}


def log(message: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 1_048_576:
            rotated = LOG_PATH.with_suffix(".log.1")
            try:
                rotated.unlink()
            except OSError:
                pass
            LOG_PATH.rename(rotated)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")
    except OSError:
        pass


def incident_error() -> str | None:
    try:
        INCIDENT_PATH.stat()
    except FileNotFoundError:
        return None
    except OSError:
        return "blocked: the incident state could not be read"
    return INCIDENT_ERROR


def record_incident(incident: dict) -> bool:
    record = {"timestamp": datetime.now(timezone.utc).isoformat(), **incident}
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with INCIDENT_PATH.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(record, allow_nan=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as error:
        if isinstance(error, FileExistsError) and incident_error() == INCIDENT_ERROR:
            return True
        log(f"INCIDENT the block could not be saved ({type(error).__name__})")
        return False
    log(f"INCIDENT {incident['reason']}; {INCIDENT_ERROR}")
    return True


# --------------------------------------------------------------------------- CLI


def cli_root() -> Path:
    """Root of the runtime managed by T3, without pinning a version."""
    override = os.environ.get("ANTIGRAVITY_CLI_ROOT")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".t3" / "tools" / "antigravity-acp" / "win32-x64"


def resolve_cli(root: Path | None = None) -> tuple[Path | None, str | None]:
    """Executable path from active.json, falling back to the newest release.

    Nothing inside the runtime is modified: it is only read.
    """
    base = root if root is not None else cli_root()
    versions = base / "versions"
    candidates: list[Path] = []

    active_file = base / "active.json"
    try:
        release = json.loads(active_file.read_text(encoding="utf-8")).get("releaseId")
    except (OSError, ValueError):
        release = None
    if isinstance(release, str) and release:
        for name in ("agy.exe", "agy"):
            candidate = versions / release / name
            if candidate.is_file():
                candidates.append(candidate)

    if not candidates:
        # Fallback: the newest executable in the versions tree.
        if not versions.is_dir():
            return None, "Antigravity runtime not found"
        for child in versions.iterdir():
            for name in ("agy.exe", "agy"):
                candidate = child / name
                if candidate.is_file():
                    candidates.append(candidate)
    if not candidates:
        return None, "Antigravity executable not found"

    newest = max(candidates, key=lambda path: path.stat().st_mtime)
    return newest, None


def usage_argv(exe: Path) -> list[str]:
    """The exact arguments of the official command. Pure and testable."""
    return [str(exe), *USAGE_ARGV]


def argv_is_safe(argv: list[str]) -> bool:
    """Rejects any argv that has been through path conversion.

    A converted `/usage` shows up as `C:/...`, `C:\\...` or with `Program Files`.
    That is the exact signature of the incident that spent an inference turn.
    """
    if not argv or len(argv) < len(USAGE_ARGV) + 1:
        return False
    if argv[1 : 1 + len(USAGE_ARGV)] != USAGE_ARGV:
        return False
    for argument in argv[1:]:
        lowered = argument.lower()
        if "program files" in lowered or re.match(r"^[a-z]:[\\/]", argument):
            return False
    return True


def run_cli(exe: Path, timeout: float = CLI_TIMEOUT_S) -> tuple[object, str | None]:
    """Runs the CLI and returns its JSON. No shell, no visible console."""
    argv = usage_argv(exe)
    if not argv_is_safe(argv):
        return None, "unsafe argv"
    if blocked := incident_error():
        return None, blocked
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, shell=False
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
            cwd=str(Path.home()),
        )
    except subprocess.TimeoutExpired:
        return None, "timed out"
    except OSError as error:
        return None, f"execution failed ({type(error).__name__})"
    if completed.returncode != 0:
        return None, f"CLI failed (exit code {completed.returncode})"
    try:
        return json.loads(completed.stdout or ""), None
    except ValueError:
        return None, "response is not JSON"


# -------------------------------------------------------------------- translation


def valid_fraction(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number < 0.0 or number > 1.0:
        return None
    return number


def window_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", text.strip().lower()).strip("-") or "window"


def group_label(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        return "Antigravity"
    # "Gemini Models" -> "Gemini"; "Claude and GPT models" -> "Claude and GPT".
    return re.sub(r"\s+models?$", "", name.strip(), flags=re.IGNORECASE)


def is_finite_number(value: object) -> bool:
    return type(value) is int or (isinstance(value, float) and math.isfinite(value))


def check_contract(payload: object) -> tuple[str | None, dict | None]:
    """Returns the rejection reason and, when inference happened, the counters seen."""
    if not isinstance(payload, dict):
        return "response not verifiable: an object was expected", None

    turns = payload.get("num_turns")
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    tokens = {
        "input_tokens": usage.get("input_tokens", payload.get("input_tokens")),
        "output_tokens": usage.get("output_tokens", payload.get("output_tokens")),
        "total_tokens": usage.get("total_tokens"),
        "thinking_tokens": usage.get("thinking_tokens"),
    }
    if any(is_finite_number(value) and value > 0 for value in (turns, *tokens.values())):
        reason = "inference detected"
        return reason, {
            "reason": reason,
            "num_turns": turns if is_finite_number(turns) else None,
            "tokens": {name: value if is_finite_number(value) else None for name, value in tokens.items()},
        }

    command = payload.get("command")
    if not isinstance(command, dict) or command.get("name") != "usage":
        return "response not verifiable: the command was not recognised as /usage", None
    if type(turns) is not int or turns != 0:
        return "response not verifiable: num_turns must be the integer 0", None
    for name, value in tokens.items():
        if name in ("total_tokens", "thinking_tokens") and name not in usage:
            continue
        if not is_finite_number(value) or value != 0:
            return f"response not verifiable: {name} must be numeric, finite and 0", None
    return None, None


def contract_error(payload: object) -> str | None:
    """The reason the zero-turn contract was rejected, if any."""
    error, _ = check_contract(payload)
    return error


def build_group_windows(name: str, buckets: list, seen: set[str]) -> tuple[list[dict], list[str]]:
    """Translates one group's buckets into T3 HTTP window entries.

    A window without a valid fraction is not emitted: the reason is recorded so the label
    can declare it instead of showing an untouched 0 %.
    """
    windows: list[dict] = []
    problems: list[str] = []
    for bucket in buckets:
        if not isinstance(bucket, dict):
            continue
        window = bucket.get("window")
        window_key = window if isinstance(window, str) else "other"
        label = WINDOW_LABELS.get(window_key, window_key)
        title = f"{name} \u00b7 {label}"
        fraction = valid_fraction(bucket.get("remaining_fraction"))
        if fraction is None:
            problems.append(f"{title}: no percentage")
            continue
        bucket_id = bucket.get("id") if isinstance(bucket.get("id"), str) else ""
        identifier = window_slug(bucket_id or f"{name}-{window_key}")
        while identifier in seen:
            identifier = f"{identifier}-2"
        seen.add(identifier)
        entry: dict = {
            "id": identifier,
            "kind": WINDOW_KINDS.get(window_key, "other"),
            # Window name without the group: the account already says whose it is, and the
            # interface composes "Gemini · Weekly" just like it does for native providers.
            "label": label,
            # T3's contract expresses consumption, not what is left.
            "usedPercent": round((1.0 - fraction) * 100.0, 2),
        }
        reset = valid_reset(bucket.get("reset_time"))
        if reset is not None:
            entry["resetsAt"] = reset
        windows.append(entry)
    return windows, problems


def build_accounts(payload: dict) -> tuple[list[dict], list[str]]:
    """Accounts grouped as the CLI does: Gemini, and Claude plus GPT.

    No `amount` and no `payg` are emitted: the CLI reports fractions, not money, and an
    invented budget would be worse than its absence.
    """
    command = payload.get("command") if isinstance(payload.get("command"), dict) else {}
    data = command.get("data") if isinstance(command.get("data"), dict) else {}
    groups = data.get("groups") if isinstance(data.get("groups"), list) else []

    accounts: list[dict] = []
    problems: list[str] = []
    seen: set[str] = set()
    for group in groups:
        if not isinstance(group, dict):
            continue
        name = group_label(group.get("name"))
        buckets = group.get("buckets") if isinstance(group.get("buckets"), list) else []
        windows, group_problems = build_group_windows(name, buckets, seen)
        problems.extend(group_problems)
        accounts.append(
            {
                "id": window_slug(f"antigravity-{name}"),
                "provider": "antigravity",
                "label": name if windows else f"{name} \u00b7 quota unavailable",
                "providerInstanceId": PROVIDER_INSTANCE,
                "windows": windows,
            }
        )
    return accounts, problems


# ------------------------------------------------------------------------ cache


class UsageCache:
    """One query per CACHE_TTL_S, on demand only. Keeps the last valid reading."""

    def __init__(self, runner=None, cli: Path | None = None) -> None:
        self._runner = runner or run_cli
        self._cli = cli
        self._lock = threading.Lock()
        self._accounts: list[dict] | None = None
        self._problems: list[str] = []
        self._fetched_at: float | None = None
        self._fetched_wall: float | None = None
        self._degraded: set[str] = set()
        self._degraded_wall: float | None = None
        self._error: str | None = None
        self._failures = 0
        self._retry_at = 0.0
        self._pending_incident: dict | None = None

    def _executable(self) -> tuple[Path | None, str | None]:
        if self._cli is not None:
            return self._cli, None
        return resolve_cli()

    def _refresh(self) -> None:
        exe, problem = self._executable()
        if exe is None:
            self._mark_failure(problem or "no executable")
            return

        started = time.monotonic()
        payload, error = self._runner(exe)
        elapsed = int((time.monotonic() - started) * 1000)
        if error is not None:
            self._mark_failure(error)
            log(f"partial failure ({elapsed}ms) reason={self._error}")
            return

        violation, incident = check_contract(payload)
        if incident is not None:
            self._pending_incident = incident
            return
        if violation is not None:
            self._mark_failure(violation)
            return

        accounts, problems = build_accounts(payload)
        windows = sum(len(account["windows"]) for account in accounts)
        if windows == 0:
            self._mark_failure("no usable windows")
            log(f"partial: no windows ({elapsed}ms) reasons={problems}")
            return

        self._accounts = accounts
        self._problems = problems
        self._fetched_at = time.monotonic()
        self._fetched_wall = time.time()
        self._degraded = {"incomplete data"} if problems else set()
        self._degraded_wall = self._fetched_wall if problems else None
        self._error = None
        self._failures = 0
        self._retry_at = 0.0
        log(
            f"ok {elapsed}ms accounts={len(accounts)} windows={windows}"
            + ("" if not problems else f" incomplete={'; '.join(problems)}")
        )

    def _mark_failure(self, error: str | None) -> None:
        self._failures += 1
        wait = min(BACKOFF_MAX_S, CACHE_TTL_S * (2 ** (self._failures - 1)))
        self._retry_at = time.monotonic() + wait
        self._error = error
        if self._accounts is not None:
            self._degraded.add("stale")
            self._degraded_wall = time.time()
        log(f"error {error} retry in {int(wait)}s")

    def _blocked_error(self) -> str | None:
        if self._pending_incident is not None:
            if record_incident(self._pending_incident):
                self._pending_incident = None
                return INCIDENT_ERROR
            return "blocked by an inference incident: the record could not be saved"
        return incident_error()

    def get(self) -> dict:
        with self._lock:
            now = time.monotonic()
            fresh = self._fetched_at is not None and now - self._fetched_at < CACHE_TTL_S
            blocked = self._blocked_error()
            if blocked is None and not fresh and now >= self._retry_at:
                self._refresh()
                blocked = self._blocked_error()

            if self._accounts is None:
                return {
                    "version": 1,
                    "accounts": [],
                    "error": blocked or self._error or "no data",
                }

            payload = json.loads(json.dumps({"version": 1, "accounts": self._accounts}))
            if blocked is not None:
                payload["error"] = blocked
            age = None if self._fetched_at is None else now - self._fetched_at
            stamps = [
                reason
                for reason in ("stale", "incomplete data")
                if reason in self._degraded
            ]
            stale = blocked is not None or (age is not None and age > STALE_AFTER_S)
            if stale and "stale" not in stamps:
                stamps.insert(0, "stale")
            for account in payload["accounts"]:
                if not account["windows"]:
                    continue
                if stamps:
                    wall = self._degraded_wall or self._fetched_wall or time.time()
                    stamp = time.strftime("%H:%M", time.localtime(wall))
                    account["label"] = f"{account['label']} \u00b7 {'/'.join(stamps)} ({stamp})"
                # Without marks nothing is appended: T3 already shows the snapshot freshness in
                # the source header, and repeating it lengthens the account name.
            return payload


CACHE = UsageCache()


# ------------------------------------------------------------------------- HTTP


def stop_token() -> str:
    try:
        return TOKEN_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


class Handler(BaseHTTPRequestHandler):
    server_version = "antigravity-quota-bridge/1.0"

    def _json(self, status: int, body: dict) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler signature
        route = self.path.split("?")[0]
        if route == HEALTH_PATH:
            exe, problem = resolve_cli()
            self._json(
                200,
                {
                    "service": SERVICE_ID,
                    "script": str(SCRIPT_PATH),
                    "script_sha256": hashlib.sha256(SCRIPT_PATH.read_bytes()).hexdigest()[:16],
                    "pid": os.getpid(),
                    "port": PORT,
                    "providerInstanceId": PROVIDER_INSTANCE,
                    "cli": None if exe is None else str(exe),
                    "cliProblem": problem,
                },
            )
            return
        if route not in (USAGE_PATH, "/"):
            self.send_response(404)
            self.end_headers()
            return
        try:
            self._json(200, CACHE.get())
        except Exception as error:  # noqa: BLE001 - the listener must not fall over
            log(f"handler {type(error).__name__}")
            self._json(500, {"version": 1, "accounts": [], "error": "internal failure"})

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler signature
        if self.path.split("?")[0] != STOP_PATH:
            self.send_response(404)
            self.end_headers()
            return
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            self.send_response(403)
            self.end_headers()
            return
        expected = stop_token()
        supplied = self.headers.get("X-Stop-Token", "") or ""
        if len(expected) < 32 or not supplied or not hmac.compare_digest(supplied, expected):
            self.send_response(403)
            self.end_headers()
            return
        self._json(200, {"stopping": True, "pid": os.getpid()})
        log("stop requested with the right token")
        threading.Thread(target=self.server.shutdown, daemon=True).start()

    def log_message(self, *args) -> None:  # silence: the bridge keeps its own log
        return


# --------------------------------------------------------------------- commands


def valid_reset(value: object) -> str | None:
    """An ISO renewal time, or None. The CLI uses the epoch (1970) for "no renewal": not a date."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.year < 2000:
        return None
    return value.strip()


def listener_identity_error(info: object) -> str | None:
    if not isinstance(info, dict):
        return "health response without identity"
    if info.get("service") != SERVICE_ID:
        return f"the port is held by another service ({info.get('service')})"
    if info.get("script") != str(SCRIPT_PATH):
        return f"the listener belongs to another script ({info.get('script')})"
    return None


def port_is_bindable() -> bool:
    """On Windows a connect to a closed port takes 1-2 s to be refused; bind is immediate."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind((HOST, PORT))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def listener_status() -> Literal["free", "own", "foreign"]:
    if port_is_bindable():
        return "free"
    connection = http.client.HTTPConnection(HOST, PORT, timeout=HEALTH_TIMEOUT_S)
    try:
        try:
            connection.connect()
        except ConnectionRefusedError:
            return "free"
        connection.request("GET", HEALTH_PATH)
        with connection.getresponse() as response:
            if response.status == 200 and listener_identity_error(json.loads(response.read(16_384))) is None:
                return "own"
    except (OSError, http.client.HTTPException, ValueError):
        return "foreign"
    finally:
        connection.close()
    return "foreign"


def local_get(path: str) -> tuple[int, str]:
    with urllib.request.urlopen(f"http://{HOST}:{PORT}{path}", timeout=3.0) as response:
        return response.status, response.read().decode("utf-8")


def cmd_status() -> int:
    try:
        _, body = local_get(HEALTH_PATH)
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"no listener on {HOST}:{PORT} ({type(error).__name__})")
        return 1
    info = json.loads(body)
    info["script_matches"] = info.get("script") == str(SCRIPT_PATH)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_stop() -> int:
    try:
        _, body = local_get(HEALTH_PATH)
        info = json.loads(body)
    except (urllib.error.URLError, TimeoutError):
        print(f"nothing to stop on {HOST}:{PORT}")
        return 0
    except ValueError:
        info = None
    if problem := listener_identity_error(info):
        print(f"{problem}; nothing is stopped")
        return 2
    token = stop_token()
    if len(token) < 32:
        print("no valid local token; no stop is sent")
        return 3
    request = urllib.request.Request(f"http://{HOST}:{PORT}{STOP_PATH}", method="POST")
    request.add_header("X-Stop-Token", token)
    try:
        with urllib.request.urlopen(request, timeout=5.0) as response:
            print(f"stop accepted (HTTP {response.status}, pid {info.get('pid')})")
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"the stop failed ({type(error).__name__})")
        return 1
    return 0


def cmd_probe() -> int:
    """One real run of the official command, without server or cache."""
    if blocked := incident_error():
        print(json.dumps({"ok": False, "error": blocked}, ensure_ascii=False))
        return 2
    exe, problem = resolve_cli()
    if exe is None:
        print(json.dumps({"ok": False, "error": problem}, ensure_ascii=False))
        return 1
    started = time.monotonic()
    payload, error = run_cli(exe)
    elapsed = int((time.monotonic() - started) * 1000)
    if error is not None:
        print(json.dumps({"ok": False, "error": error, "ms": elapsed}, ensure_ascii=False))
        return 1
    violation, incident = check_contract(payload)
    if incident is not None:
        violation = INCIDENT_ERROR if record_incident(incident) else "inference detected; the block could not be saved"
    if violation is not None:
        print(json.dumps({"ok": False, "error": violation, "ms": elapsed}, ensure_ascii=False))
        return 2
    accounts, problems = build_accounts(payload)
    print(
        json.dumps(
            {
                "ok": True,
                "ms": elapsed,
                "cli": str(exe),
                "turns": payload.get("num_turns"),
                "tokens": payload.get("usage"),
                "accounts": accounts,
                "problems": problems,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_clear_incident() -> int:
    try:
        try:
            incident = json.loads(INCIDENT_PATH.read_text(encoding="utf-8"))
        except ValueError:
            incident = None
        INCIDENT_PATH.unlink()
    except FileNotFoundError:
        print(f"no incident to clear in {INCIDENT_PATH}")
        return 0
    except OSError as error:
        print(f"the incident in {INCIDENT_PATH} could not be cleared ({type(error).__name__})", file=sys.stderr)
        return 1
    print(f"incident cleared from {INCIDENT_PATH}")
    if incident is not None:
        print(json.dumps(incident, ensure_ascii=False))
    return 0


def cmd_self_test() -> int:
    """Builds the payload from synthetic data: no CLI, no credentials."""
    sample = {
        "num_turns": 0,
        "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "id": "gemini-weekly",
                                "window": "weekly",
                                "remaining_fraction": 0.42,
                                "reset_time": "2027-02-12T00:00:00Z",
                            },
                            {"id": "gemini-5h", "window": "5h", "remaining_fraction": 1.0},
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "buckets": [
                            {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 0.0},
                            {"id": "3p-5h", "window": "5h", "remaining_fraction": None},
                        ],
                    },
                ]
            },
        },
    }
    accounts, problems = build_accounts(sample)
    payload = {"version": 1, "accounts": accounts}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    windows = [window for account in accounts for window in account["windows"]]
    assert all(isinstance(window["usedPercent"], float) for window in windows), "usedPercent is not numeric"
    assert all(0.0 <= window["usedPercent"] <= 100.0 for window in windows), "usedPercent out of range"
    assert all("amount" not in window for window in windows), "no amounts are invented"
    assert all("payg" not in window for window in windows), "no pay-as-you-go is invented"
    assert contract_error(sample) is None, "the example must satisfy the zero-turn contract"
    assert len(windows) == 3, "the window without a fraction must not be emitted"
    assert any("no percentage" in problem for problem in problems), "the gap must be declared"
    assert not argv_is_safe(["/tmp/exe", "-p", "C:/Program Files/Git/usage", "--output-format", "json"])
    print("self-test OK: no invented amounts, no invented windows")
    return 0


def serve(port: int) -> int:
    global PORT
    PORT = port
    status = listener_status()
    if status == "own":
        log(f"instance already running on {HOST}:{PORT}; this one exits")
        return 0
    if status == "foreign":
        message = f"port {PORT} is held by a process that is not this bridge on {HOST}"
        log(message)
        print(message, file=sys.stderr)
        return 1

    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as error:
        log(f"could not listen on {HOST}:{PORT} ({error})")
        return 1

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(os.urandom(16).hex(), encoding="utf-8")
    if os.name != "nt":
        TOKEN_PATH.chmod(0o600)
    PID_PATH.write_text(
        json.dumps({"pid": os.getpid(), "script": str(SCRIPT_PATH), "port": PORT, "started": time.time()}),
        encoding="utf-8",
    )

    server.daemon_threads = True
    log(f"serving http://{HOST}:{PORT}{USAGE_PATH} pid={os.getpid()}")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        log("stopped")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--provider-instance",
        default=None,
        help="T3 provider instance for these accounts; empty string to omit",
    )
    parser.add_argument(
        "--cli-root",
        default=None,
        help="Antigravity runtime root; empty string to resolve automatically",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        help="where the log, token and incident marker live",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--probe", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--stop", action="store_true")
    mode.add_argument("--clear-incident", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    return args


def apply_overrides(args: argparse.Namespace) -> None:
    """Applies the flags to the module globals the rest of the code reads."""
    global PROVIDER_INSTANCE, STATE_DIR, LOG_PATH, PID_PATH, TOKEN_PATH, INCIDENT_PATH, PORT
    if args.provider_instance is not None:
        PROVIDER_INSTANCE = args.provider_instance
    if args.state_dir:
        STATE_DIR = Path(args.state_dir).expanduser()
        LOG_PATH = STATE_DIR / "bridge.log"
        PID_PATH = STATE_DIR / "bridge.pid.json"
        TOKEN_PATH = STATE_DIR / "bridge.token"
        INCIDENT_PATH = STATE_DIR / "inference-incident.json"
    PORT = args.port


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    apply_overrides(args)
    if args.cli_root is not None:
        os.environ["ANTIGRAVITY_CLI_ROOT"] = args.cli_root
    if args.clear_incident:
        return cmd_clear_incident()
    if args.self_test:
        return cmd_self_test()
    if args.probe:
        return cmd_probe()
    if args.status:
        return cmd_status()
    if args.stop:
        return cmd_stop()
    return serve(args.port)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
