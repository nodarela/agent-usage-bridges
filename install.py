#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 nodarela
"""One installer for the local usage bridges and their T3 Code usage sources.

Unofficial. Not affiliated with, endorsed by, or maintained by T3 Tools Inc., Mistral AI or Meta.

What it does, and nothing else:
  * adds (or removes) an entry under ``usageLimitSources`` in your T3 Code ``settings.json``,
    pointing at the loopback port the bridge serves;
  * optionally copies a backup of that file first, atomically replaces it, and tells you the
    exact path you can restore from;
  * optionally starts the bridges now, and optionally starts them at login.

It never edits the bridges, never touches your T3 installation, never reads your API key and
never sends anything over the network.

    python install.py                      # basic install: both bridges, asks first
    python install.py --providers mistral  # Mistral only
    python install.py --status             # what is registered, and is it answering
    python install.py --uninstall          # remove the entries and the login items
    python install.py --restore <backup>   # put a previous settings.json back
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent

PROVIDERS = {
    "mistral": {
        "key": "mistral-quota",
        "label": "Mistral Vibe",
        "port": 8790,
        "bridge": REPO_ROOT / "bridges" / "mistral-quota" / "mistral_quota_bridge.py",
        "login_name": "Mistral quota bridge",
        "note": "documented billing endpoint, your own API key",
    },
    "antigravity": {
        "key": "antigravity-quota",
        "label": "Antigravity",
        "port": 8793,
        "bridge": REPO_ROOT / "bridges" / "antigravity-quota" / "antigravity_quota_bridge.py",
        "login_name": "Antigravity quota bridge",
        "note": "official Antigravity CLI, no agent turn",
    },
}
DEFAULT_PROVIDERS = ("mistral", "antigravity")
SETTINGS_KEY = "usageLimitSources"


# ------------------------------------------------------------------------- paths


def resolve_settings_path(explicit: str | None) -> Path:
    """Explicit flag wins, then T3CODE_HOME, then the default data directory."""
    if explicit:
        return Path(explicit).expanduser()
    home = os.environ.get("T3CODE_HOME")
    if home:
        return Path(home).expanduser() / "userdata" / "settings.json"
    return Path.home() / ".t3" / "userdata" / "settings.json"


def startup_dir() -> Path:
    """Where a login item lives, or an empty path when this platform has no support."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if not appdata:
            return Path()
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    if sys.platform.startswith("linux"):
        return Path.home() / ".config" / "autostart"
    return Path()


def login_item_path(provider: str) -> Path:
    spec = PROVIDERS[provider]
    base = startup_dir()
    if os.name == "nt":
        return base / f"{spec['login_name']}.lnk"
    return base / f"agent-usage-bridges-{provider}.desktop"


# ---------------------------------------------------------------------- settings


def load_settings(path: Path) -> tuple[dict | None, str | None]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, None
    except OSError as error:
        return None, f"the settings file could not be read ({type(error).__name__})"
    if not raw.strip():
        return {}, None
    try:
        data = json.loads(raw)
    except ValueError as error:
        return None, f"the settings file is not valid JSON ({error})"
    if not isinstance(data, dict):
        return None, "the settings file does not contain an object"
    return data, None


def write_settings(path: Path, data: dict, *, backup: bool = True) -> tuple[Path | None, str | None]:
    """Atomically replaces the file, keeping one timestamped copy first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = None
    if backup and path.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_path = path.with_name(f"{path.name}.backup-{stamp}")
        try:
            shutil.copy2(path, backup_path)
        except OSError as error:
            return None, f"the backup could not be written ({type(error).__name__})"
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError as error:
        try:
            temporary.unlink()
        except OSError:
            pass
        return None, f"the settings file could not be written ({type(error).__name__})"
    return backup_path, None


def source_entry(provider: str) -> dict:
    spec = PROVIDERS[provider]
    return {
        "kind": "http",
        "label": spec["label"],
        "url": f"http://127.0.0.1:{spec['port']}/usage",
        "managementKey": "",
        "enabled": True,
    }


def registered_providers(settings: dict) -> list[str]:
    sources = settings.get(SETTINGS_KEY)
    if not isinstance(sources, dict):
        return []
    return [name for name, spec in PROVIDERS.items() if spec["key"] in sources]


# ---------------------------------------------------------------------- autostart


def _pythonw() -> str:
    """pythonw.exe on Windows, so a login item never opens a console; the interpreter elsewhere."""
    python = sys.executable
    if os.name == "nt":
        companion = Path(python).with_name("pythonw.exe")
        if companion.exists():
            return str(companion)
    return python


def login_target(provider: str, directory: Path | None) -> Path | None:
    """The item file inside an overridden directory, or None to use the platform default."""
    if directory is None:
        return None
    if os.name == "nt":
        return directory / f"{PROVIDERS[provider]['login_name']}.lnk"
    return directory / f"agent-usage-bridges-{provider}.desktop"


def login_plan(provider: str, target: Path | None = None) -> tuple[Path, str, list[str] | None]:
    """Destination, file contents and the command that creates it, if any.

    Windows gets a shortcut to pythonw.exe, so nothing flashes at login; Linux gets a
    freedesktop entry. macOS is deliberately unsupported rather than guessed.
    """
    spec = PROVIDERS[provider]
    dest = target if target is not None else login_item_path(provider)
    if not dest:
        return Path(), "", None

    if os.name == "nt":
        script = (
            "$shell = New-Object -ComObject WScript.Shell\n"
            f"$shortcut = $shell.CreateShortcut('{dest}')\n"
            f"$shortcut.TargetPath = '{_pythonw()}'\n"
            f"$shortcut.Arguments = '\"{spec['bridge']}\" --port {spec['port']}'\n"
            f"$shortcut.WorkingDirectory = '{REPO_ROOT}'\n"
            f"$shortcut.Description = '{spec['login_name']} (unofficial)'\n"
            "$shortcut.WindowStyle = 7\n"
            "$shortcut.Save()\n"
        )
        holder = Path(os.environ.get("TEMP", str(REPO_ROOT))) / f"agent-usage-{provider}.ps1"
        return dest, script, ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(holder)]

    desktop = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={spec['login_name']} (unofficial)\n"
        f"Exec={_pythonw()} \"{spec['bridge']}\" --port {spec['port']}\n"
        f"Path={REPO_ROOT}\n"
        "X-GNOME-Autostart-enabled=true\n"
        "NoDisplay=true\n"
    )
    return dest, desktop, None


def apply_autostart(provider: str, *, dry_run: bool, target: Path | None = None) -> tuple[bool, str]:
    dest, content, command = login_plan(provider, target)
    if not dest:
        return False, "login items are not supported on this platform; start the bridge yourself"
    if dry_run:
        return True, f"would create the login item {dest}"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return False, f"could not create {dest.parent} ({type(error).__name__})"

    if command is None:
        try:
            dest.write_text(content, encoding="utf-8")
            dest.chmod(0o600)
        except OSError as error:
            return False, f"the login item could not be written ({type(error).__name__})"
        return True, f"login item created: {dest}"

    holder = Path(command[-1])
    try:
        holder.write_text(content, encoding="utf-8")
        completed = subprocess.run(command, capture_output=True, text=True, timeout=60)  # noqa: S603
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"the login item could not be created ({type(error).__name__})"
    finally:
        try:
            holder.unlink()
        except OSError:
            pass
    if completed.returncode != 0 or not dest.exists():
        return False, "the login item could not be created"
    return True, f"login item created: {dest}"


def remove_autostart(provider: str, *, dry_run: bool, target: Path | None = None) -> tuple[bool, str]:
    dest = target if target is not None else login_item_path(provider)
    if not dest:
        return False, "login items are not supported on this platform"
    if dry_run:
        return True, f"would remove {dest}"
    try:
        dest.unlink()
    except FileNotFoundError:
        return True, f"no login item at {dest}"
    except OSError as error:
        return False, f"could not remove {dest} ({type(error).__name__})"
    return True, f"login item removed: {dest}"


# ------------------------------------------------------------------------- start


def start_bridge(provider: str, *, dry_run: bool) -> tuple[bool, str]:
    spec = PROVIDERS[provider]
    command = [str(_pythonw()), str(spec["bridge"]), "--port", str(spec["port"])]
    if dry_run:
        return True, f"would start {' '.join(command)}"
    if not spec["bridge"].is_file():
        return False, f"bridge not found: {spec['bridge']}"
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(  # noqa: S603 - fixed arguments, detached on purpose
            command,
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            start_new_session=os.name != "nt",
            close_fds=True,
        )
    except OSError as error:
        return False, f"could not start the bridge ({type(error).__name__})"
    return True, f"bridge started on port {spec['port']}"


def stop_bridge(provider: str, *, dry_run: bool) -> tuple[bool, str]:
    spec = PROVIDERS[provider]
    command = [sys.executable, str(spec["bridge"]), "--port", str(spec["port"]), "--stop"]
    if dry_run:
        return True, f"would run {' '.join(command)}"
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=30)  # noqa: S603
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"could not stop the bridge ({type(error).__name__})"
    return completed.returncode == 0, (completed.stdout or completed.stderr).strip() or "stopped"


def health(provider: str) -> str:
    """Short description of what is answering on the bridge port, right now."""
    spec = PROVIDERS[provider]
    url = f"http://127.0.0.1:{spec['port']}/health"
    try:
        with urllib.request.urlopen(url, timeout=1.5) as response:
            body = json.loads(response.read(8192))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return "not answering"
    service = body.get("service") if isinstance(body, dict) else None
    return f"answering ({service})" if service else "answering (unknown service)"


# ------------------------------------------------------------------------ actions


def parse_providers(raw: str) -> tuple[list[str], str | None]:
    names: list[str] = []
    for piece in raw.replace(" ", ",").split(","):
        name = piece.strip().lower()
        if not name:
            continue
        if name not in PROVIDERS:
            return [], f"unknown provider {name!r}; choose from {', '.join(PROVIDERS)}"
        if name not in names:
            names.append(name)
    if not names:
        return [], "no provider was selected"
    return names, None


def cmd_install(args: argparse.Namespace, providers: list[str]) -> int:
    path = resolve_settings_path(args.settings)
    settings, error = load_settings(path)
    if error:
        print(f"cannot read settings: {error}\n  {path}", file=sys.stderr)
        return 1
    assert settings is not None

    sources = settings.get(SETTINGS_KEY)
    if not isinstance(sources, dict):
        sources = {}
    changed: list[str] = []
    for name in providers:
        entry = source_entry(name)
        if sources.get(PROVIDERS[name]["key"]) != entry:
            sources[PROVIDERS[name]["key"]] = entry
            changed.append(name)
    settings[SETTINGS_KEY] = sources

    print(f"settings: {path}")
    for name in providers:
        spec = PROVIDERS[name]
        mark = "added" if name in changed else "already registered"
        print(f"  {spec['label']:<12} {mark:<18} http://127.0.0.1:{spec['port']}/usage")

    if args.dry_run:
        print("dry run: nothing was written")
        return 0
    if changed or not path.exists():
        backup_path, error = write_settings(path, settings)
        if error:
            print(f"cannot write settings: {error}", file=sys.stderr)
            return 1
        if backup_path:
            print(f"  backup: {backup_path}")

    for name in providers:
        if args.start:
            ok, message = start_bridge(name, dry_run=args.dry_run)
            print(f"  {message}" if ok else f"  {message}", file=sys.stdout if ok else sys.stderr)
        if args.autostart:
            ok, message = apply_autostart(name, dry_run=args.dry_run, target=login_target(name, args.startup_dir))
            print(f"  {message}" if ok else f"  {message}", file=sys.stdout if ok else sys.stderr)

    print("\nNext: open the app's Usage view. The new sources show up under Limits.")
    print("Patches are optional: money, pay-as-you-go and Vibe tokens need them (see README).")
    print("Undo: python install.py --uninstall")
    return 0


def cmd_uninstall(args: argparse.Namespace, providers: list[str]) -> int:
    path = resolve_settings_path(args.settings)
    settings, error = load_settings(path)
    if error:
        print(f"cannot read settings: {error}", file=sys.stderr)
        return 1
    assert settings is not None
    sources = settings.get(SETTINGS_KEY)
    removed: list[str] = []
    if isinstance(sources, dict):
        for name in providers:
            if sources.pop(PROVIDERS[name]["key"], None) is not None:
                removed.append(name)
    if isinstance(sources, dict) and not sources:
        settings.pop(SETTINGS_KEY, None)
    print(f"settings: {path}")
    if args.dry_run:
        print(f"would remove: {', '.join(removed) if removed else 'nothing'}")
        for name in providers:
            print(f"  {remove_autostart(name, dry_run=True, target=login_target(name, args.startup_dir))[1]}")
        return 0
    if removed:
        backup_path, error = write_settings(path, settings)
        if error:
            print(f"cannot write settings: {error}", file=sys.stderr)
            return 1
        if backup_path:
            print(f"  backup: {backup_path}")
        print(f"  removed: {', '.join(removed)}")
    else:
        print("  nothing was registered")
    for name in providers:
        if args.stop:
            ok, message = stop_bridge(name, dry_run=False)
            print(f"  {message}" if ok else f"  {message}", file=sys.stdout if ok else sys.stderr)
        ok, message = remove_autostart(name, dry_run=False, target=login_target(name, args.startup_dir))
        print(f"  {message}")
    print("\nYour bridges' own state (logs, stop token) was left in place.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    path = resolve_settings_path(args.settings)
    settings, error = load_settings(path)
    if error:
        print(f"cannot read settings: {error}", file=sys.stderr)
        return 1
    assert settings is not None
    sources = settings.get(SETTINGS_KEY)
    sources = sources if isinstance(sources, dict) else {}
    print(f"settings: {path}")
    for name, spec in PROVIDERS.items():
        entry = sources.get(spec["key"])
        if not isinstance(entry, dict):
            print(f"  {spec['label']:<12} not registered")
            continue
        item = login_item_path(name)
        login = "login item yes" if item and item.exists() else "login item no"
        print(f"  {spec['label']:<12} {entry.get('url', '?')} | {health(name)} | {login}")
    if not sources:
        print("\nNothing is registered yet. Run: python install.py")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    source = Path(args.restore).expanduser()
    target = resolve_settings_path(args.settings)
    if not source.is_file():
        print(f"no such backup: {source}", file=sys.stderr)
        return 1
    settings, error = load_settings(source)
    if error:
        print(f"the backup is not usable: {error}", file=sys.stderr)
        return 1
    if args.dry_run:
        print(f"would restore {source} over {target}")
        return 0
    backup_path, error = write_settings(target, settings or {})
    if error:
        print(f"cannot restore: {error}", file=sys.stderr)
        return 1
    print(f"restored {target}")
    if backup_path:
        print(f"  previous file kept at {backup_path}")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        epilog="Without arguments it installs both bridges after asking for confirmation.",
    )
    parser.add_argument("--providers", default=None, help="comma separated: mistral, antigravity")
    parser.add_argument("--settings", default=None, help="path to the app's settings.json")
    parser.add_argument("--status", action="store_true", help="show what is registered")
    parser.add_argument("--uninstall", action="store_true", help="remove entries and login items")
    parser.add_argument("--restore", default=None, metavar="BACKUP", help="restore a settings backup")
    parser.add_argument("--start", action="store_true", help="start the bridges now")
    parser.add_argument("--stop", action="store_true", help="stop the bridges on uninstall")
    parser.add_argument("--autostart", action="store_true", help="start the bridges at login")
    parser.add_argument("--startup-dir", default=None, help="override the login item directory")
    parser.add_argument("--dry-run", action="store_true", help="show, change nothing")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args(argv)
    args.startup_dir = Path(args.startup_dir) if args.startup_dir else None
    return args


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.restore:
        return cmd_restore(args)
    if args.status:
        return cmd_status(args)

    if args.uninstall:
        if args.providers:
            providers, error = parse_providers(args.providers)
            if error:
                print(error, file=sys.stderr)
                return 2
        else:
            settings, _ = load_settings(resolve_settings_path(args.settings))
            providers = registered_providers(settings or {}) or list(PROVIDERS)
        return cmd_uninstall(args, providers)

    if args.providers:
        providers, error = parse_providers(args.providers)
        if error:
            print(error, file=sys.stderr)
            return 2
    else:
        providers = list(PROVIDERS)
        if not args.yes and not args.dry_run:
            print("This installs both local bridges and registers them as usage sources:")
            for name in providers:
                spec = PROVIDERS[name]
                print(f"  {spec['label']:<12} http://127.0.0.1:{spec['port']}/usage  ({spec['note']})")
            print(f"settings file: {resolve_settings_path(args.settings)}")
            answer = input("Continue? [Y/n] ").strip().lower()
            if answer not in ("", "y", "yes"):
                print("Nothing was changed.")
                return 1
    return cmd_install(args, providers)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
