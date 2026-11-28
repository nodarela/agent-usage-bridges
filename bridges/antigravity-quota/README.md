# Antigravity quota bridge

Serves what the **official Antigravity CLI** says about your allowances as a local HTTP usage
source, so the app can draw the four bars.

```bash
agy -p "/usage" --output-format json
```

That print-mode command answers with the allowance buckets and does not start an agent turn:
`num_turns: 0` and every token counter at zero. The bridge verifies exactly that before publishing
anything. It never calls an internal Google API, never spoofs a client, and does not restore the
reader T3 Code retired in `v0.1.13` (PR #43026).

> **Antigravity uses the official CLI. Third-party automation may be subject to provider
> restrictions. Use at your own responsibility.** This project is not affiliated with, endorsed by,
> or maintained by Google. Nothing here has been authorised by Google, and no such approval is
> implied.

## Requirements

- Python 3.10+, standard library only.
- Antigravity installed through the app, so its runtime lives under
  `~/.t3/tools/antigravity-acp/` (`win32-x64` on Windows). Set `ANTIGRAVITY_CLI_ROOT` to point
  somewhere else; `--cli-root` does the same for one run.
- Optional: the quota-card patch for the bar rendering. The bridge works with stock T3 Code, which
  shows the accounts as rows.

## Install

```bash
python antigravity_quota_bridge.py --probe     # one real run; prints what it read
python antigravity_quota_bridge.py             # serve on 127.0.0.1:8793
```

The one-shot installer at the repository root does this for you, together with the Mistral bridge:

```bash
python install.py --providers antigravity
```

## Add it to the app

Settings → Usage sources → HTTP, with `http://127.0.0.1:8793/usage`, or let `install.py` write the
entry. A typical `settings.json` block:

```json
"usageLimitSources": {
  "antigravity-quota": {
    "kind": "http",
    "label": "Antigravity",
    "url": "http://127.0.0.1:8793/usage",
    "managementKey": "",
    "enabled": true
  }
}
```

`providerInstanceId` defaults to `antigravity`, which is the instance the app uses for these
accounts. If your installation names it differently, pass `--provider-instance` or set
`ANTIGRAVITY_PROVIDER_INSTANCE`; an unknown id only costs the provider accent, never a broken row.

## Options

| Flag | Effect |
|---|---|
| `--port N` | Serve on another port (default `8793`) |
| `--provider-instance ID` | Provider instance used for the accent and icon; empty string omits it |
| `--cli-root PATH` | Runtime root to resolve `agy` from; empty string resolves automatically |
| `--state-dir PATH` | Where the log, stop token and incident marker live |
| `--probe` | One real run of the CLI, without server or cache |
| `--status` | What is listening on the port, and where the CLI was resolved |
| `--stop` | Stop the instance started from this file, by identity and token |
| `--clear-incident` | Lift the block left by a detected inference |

## What you see

Four windows in two accounts, exactly as the CLI groups them:

| Account | Windows |
|---|---|
| Gemini | `5 h`, `Weekly` |
| Claude and GPT | `5 h`, `Weekly` |

`usedPercent` is the inverse of the fraction the CLI reports; a fraction the CLI omits does not
become `0 %`, the window is dropped and the account says `quota unavailable`. No amounts and no
pay-as-you-go are emitted: the CLI reports fractions, not money.

## Behaviour under failure

- One query per minute at most, and only when a client asks.
- Backoff from 60 s up to 300 s; the last valid reading is kept and labelled `stale`.
- If a run comes back with turns or tokens above zero, the answer is discarded, an incident marker
  is written to the state directory, and the CLI is not invoked again — not even after a restart —
  until `--clear-incident`. That is the guard against the path-conversion accident that once spent
  a real turn.
- `resetsAt` is omitted when the CLI reports the epoch, which it uses to mean "no renewal".

## Start with your session (optional)

```powershell
# Windows: a shortcut to pythonw.exe in shell:startup, no console window
python install.py --providers antigravity --autostart
```

```bash
# Linux: a freedesktop autostart entry
python install.py --providers antigravity --autostart
```

macOS has no login item support here on purpose; start the bridge yourself.

## Uninstall

```bash
python install.py --uninstall --providers antigravity
```

That removes the settings entry and the login item. The bridge's own state directory (log, stop
token) is left alone; delete it if you want a clean slate.

## Tests

```bash
python -m unittest discover -p "test_antigravity_quota_bridge.py"
```

Every test runs on synthetic CLI responses. None invokes the real CLI, so no test can consume
quota.
