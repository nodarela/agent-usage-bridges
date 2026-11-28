#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 nodarela
"""Local quota bridge: your Mistral budget as a T3 Code HTTP usage source.

Unofficial. Not affiliated with, endorsed by, or maintained by Mistral AI or T3 Tools Inc.

It serves http://127.0.0.1:<port>/usage with the budget that
``GET https://api.mistral.ai/v1/billing/budget`` reports for *your own* API key.
That endpoint is published in Mistral's OpenAPI specification under "(beta) Billing"
and needs the ``see_org_inference_usage`` permission.

Guarantees, each covered by a test:
  * Read-only: one GET request. No inference, nothing written to your Mistral account.
  * The API key is read at run time and never written, logged or served.
  * Unknown stays unknown: a missing percentage, amount or currency is never shown as zero.
  * No request is made unless a client asks, and at most one per minute.
  * The listener binds to 127.0.0.1 only and rejects foreign Host headers.

Python 3.10+, standard library only.

    python mistral_quota_bridge.py                 # serve on 127.0.0.1:8790
    python mistral_quota_bridge.py --demo          # synthetic data: no key, no network
    python mistral_quota_bridge.py --self-test     # print synthetic payloads and exit
    python mistral_quota_bridge.py --status        # who is listening on the port
    python mistral_quota_bridge.py --stop          # stop the instance started from this file
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

SERVICE_ID = "mistral-quota-bridge/1.0"
HOST = "127.0.0.1"
DEFAULT_PORT = 8790
USAGE_PATH = "/usage"
HEALTH_PATH = "/health"
STOP_PATH = "/shutdown"
# Deliberately not configurable: the key is only ever sent to this origin.
BUDGET_URL = "https://api.mistral.ai/v1/billing/budget"
KEY_ENV = "MISTRAL_API_KEY"
DEFAULT_PROVIDER_INSTANCE = "acpRegistry_mistral_vibe"
CACHE_TTL_S = 60.0
STALE_AFTER_S = CACHE_TTL_S * 2
HTTP_TIMEOUT_S = 15.0
BACKOFF_MAX_S = 300.0
LOG_MAX_BYTES = 1_048_576
SCRIPT_PATH = Path(os.path.abspath(__file__))

STALE = "stale"
INCOMPLETE = "incomplete data"


def default_state_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    else:
        base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "mistral-quota-bridge"


STATE_DIR = default_state_dir()


def log_path() -> Path:
    return STATE_DIR / "bridge.log"


def token_path() -> Path:
    return STATE_DIR / "stop.token"


def auth_path() -> Path:
    return STATE_DIR / "usage-auth.txt"


def log(message: str) -> None:
    """Status and timings only. Keys, amounts and response bodies are never logged."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        path = log_path()
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            path.replace(path.with_suffix(".log.1"))
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {message}\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- translation


def valid_number(value: object) -> float | None:
    """A finite, non-negative number, or None. Booleans and strings are not numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        return None
    return number


def valid_currency(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def valid_reset(value: object) -> str | None:
    """An ISO 8601 timestamp with a time zone, from this century. Anything else is omitted."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.year < 2000:
        return None
    return value


def payg_state(value: object) -> str:
    """Pay-as-you-go is three-valued: silence is not a "no"."""
    if isinstance(value, bool):
        return "enabled" if value else "disabled"
    return "unknown"


def money(value: float | None, currency: str | None) -> str:
    if value is None:
        return "unavailable"
    return f"{value:,.2f} {currency}" if currency else f"{value:,.2f}"


def build_account(
    account_id: str,
    label: str,
    detail: object,
    *,
    window_id: str,
    with_payg: bool,
    structured: bool,
    provider_instance: str | None,
) -> dict | None:
    if not isinstance(detail, dict) or not detail:
        return None
    raw_percent = valid_number(detail.get("usage_percentage"))
    limit = valid_number(detail.get("initial_budget"))
    currency = valid_currency(detail.get("currency"))
    used = None if raw_percent is None or limit is None else limit * raw_percent / 100.0
    remaining = None if used is None or limit is None else max(0.0, limit - used)
    payg = payg_state(detail.get("payg_enabled")) if with_payg else None

    parts = [
        f"{money(used, currency)} of {money(limit, currency)}",
        f"{money(remaining, currency)} left",
    ]
    if used is not None:
        parts.append("derived from %")
    if raw_percent is not None and raw_percent > 100.0:
        parts.append(f"over budget ({raw_percent:.1f}%)")
    if payg is not None:
        parts.append({"enabled": "PAYG on", "disabled": "PAYG off"}.get(payg, "PAYG unknown"))
    sentence = " · ".join(parts)

    account: dict = {"id": account_id, "label": label, "provider": "mistral", "windows": []}
    if provider_instance:
        account["providerInstanceId"] = provider_instance

    if raw_percent is None:
        account["label"] = f"{label} · {sentence} · percentage unavailable"
        return account

    window: dict = {
        "id": window_id,
        "kind": "monthly",
        # T3 accepts 0..100; an overrun is spelled out in the text above.
        "usedPercent": round(min(raw_percent, 100.0), 2),
        "label": sentence,
    }
    if structured:
        # Needs the quota-card patch: money and PAYG travel as fields, not as text.
        window["label"] = "Monthly budget"
        if limit is not None and currency is not None:
            amount: dict = {"limit": limit, "currency": currency}
            if used is not None and remaining is not None:
                amount.update(
                    used=round(used, 2), remaining=round(remaining, 2), derivedFromPercent=True
                )
            window["amount"] = amount
        else:
            window["label"] = sentence
        if payg is not None:
            window["payg"] = payg
    reset = valid_reset(detail.get("reset_at"))
    if reset:
        window["resetsAt"] = reset
    account["windows"] = [window]
    return account


def build_accounts(
    budget: object,
    *,
    structured: bool = False,
    provider_instance: str | None = DEFAULT_PROVIDER_INSTANCE,
) -> list[dict]:
    """Translates a budget response into T3 quota accounts. Pure function."""
    body = budget if isinstance(budget, dict) else {}
    candidates = (
        build_account(
            "vibe-code",
            "Vibe Code",
            body.get("vibe_budget"),
            window_id="vibe-monthly",
            with_payg=True,
            structured=structured,
            provider_instance=provider_instance,
        ),
        # The API specification says payg_enabled is only meaningful for the Vibe budget.
        build_account(
            "api-studio",
            "API / Studio",
            body.get("api_budget"),
            window_id="api-monthly",
            with_payg=False,
            structured=structured,
            provider_instance=None,
        ),
    )
    return [account for account in candidates if account is not None]


def merge_accounts(previous: list[dict] | None, fresh: list[dict]) -> tuple[list[dict], bool]:
    """A partial response never erases a budget that is already known."""
    if not previous:
        return fresh, False
    known = {account["id"]: account for account in previous}
    merged: list[dict] = []
    preserved = False
    for account in fresh:
        prior = known.pop(account["id"], None)
        if prior is not None and not account["windows"] and prior["windows"]:
            merged.append(prior)
            preserved = True
        else:
            merged.append(account)
    if known:
        merged.extend(known.values())
        preserved = True
    return merged, preserved


# --------------------------------------------------------------------------- credentials


def key_from_env() -> str | None:
    return os.environ.get(KEY_ENV, "").strip() or None


def key_from_vibe_keyring() -> str | None:
    """Opt-in: reuse the key the Mistral Vibe CLI stored in the OS keyring.

    Only works when this script runs with the Python interpreter that has Vibe installed.
    """
    from vibe.utils.keyring import get_api_key_from_keyring  # type: ignore[import-not-found]

    return get_api_key_from_keyring(KEY_ENV) or None


KEY_SOURCES: dict[str, Callable[[], str | None]] = {
    "env": key_from_env,
    "vibe-keyring": key_from_vibe_keyring,
}


# --------------------------------------------------------------------------- network


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would replay the credential header to another URL, so none is followed."""

    def redirect_request(self, *args, **kwargs):  # noqa: D102, ANN002, ANN003
        return None


def auth_header(style: str, api_key: str) -> tuple[str, str]:
    # The official Mistral Vibe CLI sends a bearer token; the OpenAPI spec lists x-api-key.
    if style == "x-api-key":
        return "x-api-key", api_key
    return "Authorization", f"Bearer {api_key}"


def fetch_budget(api_key: str, style: str = "bearer") -> tuple[dict | None, str | None]:
    name, value = auth_header(style, api_key)
    request = urllib.request.Request(
        BUDGET_URL, headers={name: value, "Accept": "application/json"}, method="GET"
    )
    try:
        opener = urllib.request.build_opener(NoRedirect)
        with opener.open(request, timeout=HTTP_TIMEOUT_S) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        hint = " (key lacks see_org_inference_usage)" if error.code == 403 else ""
        return None, f"HTTP {error.code}{hint}"
    except (urllib.error.URLError, OSError, ValueError) as error:
        return None, type(error).__name__
    if not isinstance(body, dict):
        return None, "unexpected response"
    return body, None


SYNTHETIC_BUDGET: dict = {
    "vibe_budget": {
        "initial_budget": 200.0,
        "usage_percentage": 42.5,
        "currency": "EUR",
        "payg_enabled": False,
        "reset_at": "2030-01-01T00:00:00Z",
    },
    "api_budget": {
        "initial_budget": 40.0,
        "usage_percentage": 10.0,
        "currency": "EUR",
        "reset_at": "2030-01-01T00:00:00Z",
    },
}


# --------------------------------------------------------------------------- cache


class BudgetCache:
    """On demand only: at most one request per TTL, with backoff, keeping the last good data."""

    def __init__(
        self,
        key_source: Callable[[], str | None],
        fetch: Callable[[str], tuple[dict | None, str | None]],
        *,
        structured: bool = False,
        provider_instance: str | None = DEFAULT_PROVIDER_INSTANCE,
    ) -> None:
        self._lock = threading.Lock()
        self._key_source = key_source
        self._fetch = fetch
        self._structured = structured
        self._provider_instance = provider_instance
        self.accounts: list[dict] | None = None
        self.fetched_at: float | None = None
        self.degraded: set[str] = set()
        self.error: str | None = None
        self.failures = 0
        self.retry_at = 0.0

    def _fail(self, reason: str) -> None:
        self.failures += 1
        wait = min(BACKOFF_MAX_S, CACHE_TTL_S * (2 ** (self.failures - 1)))
        self.retry_at = time.monotonic() + wait
        self.error = reason
        if self.accounts is not None:
            self.degraded.add(STALE)
        log(f"error {reason}; retry in {int(wait)}s")

    def _refresh(self) -> None:
        try:
            api_key = self._key_source()
        except Exception as error:  # noqa: BLE001 - a keyring may fail in many ways
            self._fail(f"credential source failed ({type(error).__name__})")
            return
        if not api_key:
            self._fail("no API key available")
            return
        started = time.monotonic()
        budget, problem = self._fetch(api_key)
        if budget is None:
            self._fail(problem or "budget unavailable")
            return
        built = build_accounts(
            budget, structured=self._structured, provider_instance=self._provider_instance
        )
        if not any(account["windows"] for account in built):
            # Never publish an empty or percentage-less answer as a fresh reading.
            self._fail("response has no usable budget window")
            return
        self.accounts, preserved = merge_accounts(self.accounts, built)
        self.degraded = {INCOMPLETE} if preserved else set()
        self.fetched_at = time.monotonic()
        self.error = None
        self.failures = 0
        self.retry_at = 0.0
        log(f"ok {int((self.fetched_at - started) * 1000)}ms accounts={len(self.accounts)}")

    def get(self) -> dict:
        with self._lock:
            now = time.monotonic()
            fresh = self.fetched_at is not None and now - self.fetched_at < CACHE_TTL_S
            if not fresh and now >= self.retry_at:
                self._refresh()
            if self.accounts is None:
                return {"version": 1, "accounts": [], "error": self.error or "no data"}
            payload = json.loads(json.dumps({"version": 1, "accounts": self.accounts}))
            marks = set(self.degraded)
            if self.fetched_at is not None and time.monotonic() - self.fetched_at > STALE_AFTER_S:
                marks.add(STALE)
            if marks:
                suffix = "/".join(sorted(marks, reverse=True))
                for account in payload["accounts"]:
                    account["label"] = f"{account['label']} · {suffix}"
            return payload


# --------------------------------------------------------------------------- HTTP surface


def auth_state() -> tuple[str, str | None]:
    """Optional bearer protection for /usage. It never fails open.

    ("disabled", None)  the auth file does not exist (default)
    ("enabled", token)  the file holds a non-empty token
    ("invalid", why)    the file exists but is empty or unreadable: every request is refused
    """
    try:
        raw = auth_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return "disabled", None
    except (OSError, UnicodeError) as error:
        return "invalid", f"auth file unreadable ({type(error).__name__})"
    token = raw.strip()
    return ("enabled", token) if token else ("invalid", "auth file is empty")


def stop_token() -> str:
    try:
        return token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def same_secret(supplied: str, expected: str) -> bool:
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def make_handler(cache: BudgetCache) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = SERVICE_ID

        def _json(self, status: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _empty(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _local_host(self) -> bool:
            # Blocks DNS rebinding: a web page cannot make the browser send our loopback name.
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self) -> None:  # noqa: N802
            if not self._local_host():
                self._empty(403)
                return
            parsed = urllib.parse.urlparse(self.path)
            state, detail = auth_state()
            if parsed.path == HEALTH_PATH:
                self._json(
                    200,
                    {
                        "service": SERVICE_ID,
                        "script": str(SCRIPT_PATH),
                        "script_sha256": hashlib.sha256(SCRIPT_PATH.read_bytes()).hexdigest()[:16],
                        "pid": os.getpid(),
                        "port": self.server.server_address[1],
                        "auth": state,
                    },
                )
                return
            if parsed.path != USAGE_PATH:
                self._empty(404)
                return
            if state == "invalid":
                self._json(503, {"version": 1, "accounts": [], "error": detail})
                return
            if state == "enabled":
                header = self.headers.get("Authorization", "")
                supplied = header[7:] if header.lower().startswith("bearer ") else ""
                if not supplied or not same_secret(supplied, detail or ""):
                    self._json(401, {"version": 1, "accounts": [], "error": "unauthorized"})
                    return
            try:
                self._json(200, cache.get())
            except Exception as error:  # noqa: BLE001
                log(f"handler {type(error).__name__}")
                self._empty(500)

        def do_POST(self) -> None:  # noqa: N802
            if not self._local_host():
                self._empty(403)
                return
            if self.path != STOP_PATH:
                self._empty(404)
                return
            expected = stop_token()
            supplied = self.headers.get("X-Stop-Token", "")
            # An empty or short token file authorizes nothing.
            if len(expected) < 32 or not supplied or not same_secret(supplied, expected):
                self._empty(403)
                return
            self._json(200, {"stopping": True, "pid": os.getpid()})
            threading.Thread(target=self.server.shutdown, daemon=True).start()

        def log_message(self, *args) -> None:  # noqa: ANN002
            return

    return Handler


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR would let a second process listen on a busy port.
    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


# --------------------------------------------------------------------------- commands


def local_health(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}{HEALTH_PATH}", timeout=3.0) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def is_own_instance(info: dict | None) -> bool:
    return bool(info) and info.get("service") == SERVICE_ID and info.get("script") == str(SCRIPT_PATH)


def cmd_status(port: int) -> int:
    info = local_health(port)
    if info is None:
        print(f"no bridge answering on {HOST}:{port}")
        return 1
    print(json.dumps({**info, "script_matches": is_own_instance(info)}, indent=2))
    return 0


def cmd_stop(port: int) -> int:
    info = local_health(port)
    if info is None:
        print(f"nothing to stop on {HOST}:{port}")
        return 0
    if not is_own_instance(info):
        print(f"port {port} belongs to another program; it was left alone")
        return 2
    token = stop_token()
    if len(token) < 32:
        print("no valid local stop token; nothing was sent")
        return 3
    request = urllib.request.Request(f"http://{HOST}:{port}{STOP_PATH}", method="POST")
    request.add_header("X-Stop-Token", token)
    try:
        with urllib.request.urlopen(request, timeout=5.0):
            print(f"stop accepted (pid {info.get('pid')})")
    except (urllib.error.URLError, OSError) as error:
        print(f"stop failed ({type(error).__name__})")
        return 1
    return 0


def cmd_self_test() -> int:
    for structured in (False, True):
        accounts = build_accounts(SYNTHETIC_BUDGET, structured=structured)
        print(json.dumps({"version": 1, "accounts": accounts}, ensure_ascii=False, indent=2))
    print("self-test: synthetic data only, no key read, no network used")
    return 0


def serve(cache: BudgetCache, port: int) -> int:
    try:
        server = BridgeServer((HOST, port), make_handler(cache))
    except OSError:
        if is_own_instance(local_health(port)):
            log(f"already running on {HOST}:{port}; exiting")
            return 0
        message = f"port {port} is busy with another program"
        log(message)
        print(message, file=sys.stderr)
        return 1
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    token_file = token_path()
    token_file.write_text(os.urandom(16).hex(), encoding="utf-8")
    if os.name != "nt":
        token_file.chmod(0o600)
    state, detail = auth_state()
    if state == "invalid":
        log(f"ERROR {detail}; /usage will answer 503")
    log(f"serving http://{HOST}:{port}{USAGE_PATH} pid={os.getpid()}")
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
        "--key-source",
        choices=sorted(KEY_SOURCES),
        default="env",
        help=f"env reads ${KEY_ENV} (default); vibe-keyring reuses the Vibe CLI credential",
    )
    parser.add_argument("--auth-header", choices=("bearer", "x-api-key"), default="bearer")
    parser.add_argument(
        "--format",
        choices=("text", "structured"),
        default="text",
        help="structured sends money and PAYG as fields and needs the quota-card patch",
    )
    parser.add_argument(
        "--provider-instance",
        default=DEFAULT_PROVIDER_INSTANCE,
        help="T3 provider instance of the Vibe account; empty string to omit",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="serve synthetic data")
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--stop", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    return args


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.self_test:
        return cmd_self_test()
    if args.status:
        return cmd_status(args.port)
    if args.stop:
        return cmd_stop(args.port)
    if args.demo:
        key_source: Callable[[], str | None] = lambda: "demo"
        fetch: Callable[[str], tuple[dict | None, str | None]] = lambda _: (SYNTHETIC_BUDGET, None)
    else:
        key_source = KEY_SOURCES[args.key_source]
        fetch = lambda key: fetch_budget(key, args.auth_header)
    cache = BudgetCache(
        key_source,
        fetch,
        structured=args.format == "structured",
        provider_instance=args.provider_instance or None,
    )
    return serve(cache, args.port)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
