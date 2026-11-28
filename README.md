<p align="center">
  <img src="assets/nodarela-logo-horizontal.svg" alt="NODARELA" width="520">
</p>

<h1 align="center">Agent Usage Bridges</h1>

<p align="center">See what your coding agents have left, without guessing.</p>

> **Unofficial.** This project is not affiliated with, endorsed by, or maintained by T3 Tools Inc.,
> Mistral AI, Google or Meta. Product names are used only to say what each piece works with.
>
> **Use at your own responsibility.** This project operates through documented provider interfaces
> — the official CLI where one exists — and is intended as a local visibility layer. It does not
> bypass quotas, authentication or provider restrictions.

<p align="center">
  <img src="assets/quota-cards-illustration.svg" alt="Quota cards for Codex, Claude, Mistral Vibe, Antigravity and Muse Code with synthetic data" width="860">
</p>

<p align="center"><sub>Illustration of the patched Limits view with synthetic data and no provider
logos. Antigravity is drawn with its four windows, as the app shows them.</sub></p>

## Quick start

From the repository to a working source in four steps. Nothing is downloaded at install time, and
nothing is installed outside your own settings file.

**1. Get the code**

```bash
git clone https://github.com/nodarela/agent-usage-bridges.git
cd agent-usage-bridges
```

No git? Use **Code → Download ZIP**, unzip it, and run the commands below from that folder.

**2. Check Python**

```bash
python --version
```

Python 3.10 or newer. Standard library only: there is nothing to `pip install`. On Windows the
launcher is often `py`; use `py` wherever this page says `python`.

**3. See it work before installing anything (optional)**

```bash
python bridges/mistral-quota/mistral_quota_bridge.py --demo
```

Open <http://127.0.0.1:8790/usage> and press `Ctrl+C` when you are done. Synthetic data, no key, no
network request.

**4. Install**

```bash
python install.py
```

It prints what it is about to add, asks for confirmation, copies `settings.json` to a timestamped
backup, writes one `usageLimitSources` entry per bridge, and prints the backup path. Choose
providers yourself with `--providers mistral` or `--providers mistral,antigravity`. Antigravity is
never enabled implicitly.

**5. Open the app**

Usage → Limits. The new sources appear there. On stock `v0.1.13` each one is a row of numbers; the
cards in the picture above need the patches listed below.

**6. Check, undo, restore**

```bash
python install.py --status              # registered? answering?
python install.py --uninstall           # remove the entries and the login items
python install.py --restore BACKUP      # put a settings.json backup back
```

### Installer options

| Flag | Effect |
|---|---|
| `--providers mistral,antigravity` | Which bridges to register; Antigravity is opt-in |
| `--dry-run` | Print the exact change, write nothing |
| `--start` | Start the bridges now, detached |
| `--autostart` | Add a login item: a `pythonw` shortcut on Windows, a freedesktop entry on Linux |
| `--settings PATH` | Use another `settings.json`, for a second installation or a test |
| `--status` | Show what is registered and whether the bridge answers |
| `--uninstall` | Remove the entries and the login items; the bridge's own state directory stays |
| `--restore BACKUP` | Replace `settings.json` with a backup, keeping the current file first |

macOS has no login item support on purpose. Running a bridge yourself, with or without a login item,
is the same source; the difference is only who starts it.

## What is here

| Piece | What it does | Needs |
|---|---|---|
| [Mistral quota bridge](bridges/mistral-quota/) | Serves your Mistral budget as a local HTTP usage source | Python 3.10+ and your own API key |
| [Antigravity quota bridge](bridges/antigravity-quota/) | Serves the four Antigravity allowances the official CLI reports | Python 3.10+, Antigravity installed |
| [Installer](install.py) | Registers either or both sources in the app, with backup and uninstall | Python 3.10+ |
| [Patch 0001: quota cards](patches/) | HTTP usage sources get the same cards as native providers, with money and pay-as-you-go | T3 Code source, `v0.1.13` |
| [Patch 0002: Vibe token usage](patches/) | Reads Mistral Vibe's local session store into the Tokens and Cost views | Patch 0001 |
| [Patch 0003: Muse limits](patches/) | Experimental: shows Muse Code limits between sessions via `muse usage --json` | T3 Code source, `v0.1.13` |

> **Antigravity** uses the official CLI (`agy -p "/usage" --output-format json`). Third-party
> automation may be subject to provider restrictions. Use at your own responsibility.

The bridges work on their own. The patches are optional.

## What needs a patch

| What you see | Stock `v0.1.13` | Needs |
|---|---|---|
| Both bridges registered as usage sources | yes | nothing |
| Antigravity accounts and windows, as rows | yes | nothing |
| Quota cards with bar, pace and reset for HTTP sources | — | patch 0001 |
| Money and pay-as-you-go fields on those cards | — | patch 0001, plus `--format structured` from the Mistral bridge |
| Mistral Vibe tokens and cost | — | patch 0002 |
| Muse Code limits between sessions | — | patch 0003, experimental |

## Principles

- **Unknown is not zero.** A missing percentage, amount or currency is shown as missing.
- **No inference.** Nothing here sends a prompt or starts a model turn; the Antigravity bridge
  refuses to publish an answer that contains one.
- **Local first.** Credentials stay on your machine; both bridges listen on loopback only.
- **Estimates are labelled.** Derived money says `derived from %`; subscription budgets are never
  mixed with API-price estimates.
- **Documented interfaces.** The Mistral bridge calls a published billing endpoint; the Antigravity
  bridge runs the vendor's own command. Nothing scrapes an undocumented API.

## Verification status

| Piece | Checked | Not checked |
|---|---|---|
| Mistral bridge | 34 offline tests; demo mode on Windows 11; both payload formats decode with the unmodified `v0.1.13` contract | This public version against the live API; Linux and macOS |
| Antigravity bridge | 47 offline tests, none invoking the CLI; `--self-test` and `--probe` run; four windows confirmed against the real command before publication | A live allowance on another machine; Linux and macOS |
| Installer | 20 tests over a temporary settings file; install, status, uninstall and restore round-trip on Windows 11 | macOS login items (unsupported on purpose) |
| Patches | Apply cleanly to `v0.1.13`; targeted tests, upstream format and lint hooks, monorepo type check | Browser tests; regenerating translation catalogs |
| Muse limits | Synthetic allowances | A live allowance; the feature is experimental |

## Examples

All data in this repository is synthetic.

| File | Use |
|---|---|
| `bridges/mistral-quota/examples/` | A budget response and both payloads the bridge produces from it |
| `bridges/antigravity-quota/examples/` | The CLI answer and the payload the bridge produces from it |
| `examples/make-vibe-store.mjs` | Writes a fake Vibe session store to try patch 0002 |
| `examples/muse-usage.synthetic.json` | Shape of `muse usage --json` read by patch 0003 |
| `examples/t3-settings.example.json` | A usage source entry |

## Tests

```bash
python -m unittest discover -s tests -p "test_*.py"                       # installer
python -m unittest discover -s bridges/antigravity-quota -p "test_*.py"   # Antigravity bridge
python -m unittest discover -s bridges/mistral-quota -p "test_*.py"       # Mistral bridge
```

## License and credits

MIT, see [LICENSE](LICENSE). The patches modify T3 Code, © T3 Tools Inc., also MIT; its license is in
[`patches/UPSTREAM-LICENSE`](patches/UPSTREAM-LICENSE). Full attributions in [NOTICE.md](NOTICE.md).
