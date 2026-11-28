# Mistral quota bridge

Publishes the budget of **your own** Mistral account as a local HTTP usage source:
`http://127.0.0.1:8790/usage`. Unofficial; not affiliated with Mistral AI.

One file, Python 3.10+, standard library only. It calls one read-only endpoint,
`GET /v1/billing/budget`, which Mistral lists as **beta** (see
[the API notes](../../docs/mistral-billing-api.md)).

## Requirements

- Python 3.10 or newer.
- A Mistral API key of an account that may read usage (`see_org_inference_usage` permission).
  Without it the API refuses the request and the bridge reports the status code.
- Your use of the API is governed by your agreement with Mistral. Do not share your key.

## Install

Copy `mistral_quota_bridge.py` to a folder you control. There is nothing else to install.

### Choose where the key comes from

**Environment variable (default):**

```powershell
# Windows PowerShell, current window only
$env:MISTRAL_API_KEY = "<your key>"
python .\mistral_quota_bridge.py
```

```bash
# Linux / macOS (untested platforms)
MISTRAL_API_KEY="<your key>" python3 mistral_quota_bridge.py
```

**Reuse the Mistral Vibe CLI credential (opt-in):** run the bridge with the Python interpreter of
your Vibe installation and ask for it explicitly. The keyring is never read otherwise.

```powershell
& "<vibe-install>\Scripts\python.exe" .\mistral_quota_bridge.py --key-source vibe-keyring
```

## Add it to the app

Add a usage provider of type HTTP with URL `http://127.0.0.1:8790/usage` (Settings → Providers →
Usage providers). Equivalent settings entry:
[`examples/t3-settings.example.json`](../../examples/t3-settings.example.json).

## Options

| Option | Default | Meaning |
|---|---|---|
| `--port` | `8790` | Loopback port |
| `--key-source` | `env` | `env` or `vibe-keyring` |
| `--auth-header` | `bearer` | `bearer` (what the official CLI sends) or `x-api-key` (what the API specification lists; not yet exercised live) |
| `--format` | `text` | `text` works on the unmodified app. `structured` sends money and pay-as-you-go as fields and needs patch 0001 |
| `--provider-instance` | `acpRegistry_mistral_vibe` | App instance whose icon and accent the Vibe account borrows; `""` to omit |
| `--demo` | | Synthetic data, no key, no network |
| `--self-test` | | Print synthetic payloads and exit |
| `--status` / `--stop` | | Inspect or stop the instance started from this same file |

## What you see

| Field | Source |
|---|---|
| Percentage | `usage_percentage`; above 100 the bar stops at 100 and the text says `over budget` |
| Money used and left | Percentage × `initial_budget`, labelled `derived from %` |
| Currency | `currency`; never assumed |
| Reset | `reset_at` |
| Pay-as-you-go | `payg_enabled`, Vibe budget only; absent means `unknown` |

If a refresh fails, the last good figures stay and the label says `stale`. If one budget disappears
from a response, it is kept and marked `incomplete data`.

## Start with your session (optional)

Windows: create a shortcut in `shell:startup` targeting `pythonw.exe`, with the script path and
options as arguments. Prefer `--key-source vibe-keyring` for autostart: persisting
`MISTRAL_API_KEY` with `setx` stores it in plain text in the registry.

## Protect the endpoint (optional)

Create `usage-auth.txt` containing a random string in the state directory
(`%LOCALAPPDATA%\mistral-quota-bridge` on Windows, `~/.local/state/mistral-quota-bridge`
elsewhere) and set the same string as the source's management key. The app sends it as
`Authorization: Bearer`.

## Uninstall

Run `python mistral_quota_bridge.py --stop`, remove the usage source and the autostart entry, then
delete the script and its state directory.

## Tests

```bash
python -m unittest discover -s bridges/mistral-quota -v
```

Offline, synthetic data, no key.
