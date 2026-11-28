<p align="center">
  <img src="assets/nodarela-logo-horizontal.svg" alt="NODARELA" width="520">
</p>

<h1 align="center">Agent Usage Bridges</h1>

<p align="center">Remaining quota, tokens and cost for Mistral Vibe, Antigravity and Muse Code, inside T3 Code.</p>

> **Unofficial.** Not affiliated with, endorsed by, or maintained by T3 Tools Inc., Mistral AI, Google
> or Meta. Everything here runs through documented interfaces (the official CLI where one exists)
> and does not bypass quotas, authentication or provider restrictions. Use at your own responsibility.

<p align="center">
  <img src="assets/quota-cards-illustration.svg" alt="Quota cards for Codex, Claude, Mistral Vibe, Antigravity and Muse Code with synthetic data" width="860">
</p>

<p align="center"><sub>Illustration of the patched Limits view with synthetic data and no provider
logos. Antigravity is drawn with its four windows, as the app shows them.</sub></p>

## What it gives you

| Capability | Detail |
|---|---|
| **Mistral Vibe** | Your budget as a local HTTP usage source: two accounts, money in their own currency, pay-as-you-go, renewal |
| **Antigravity** | Four allowance windows (Gemini and Claude/GPT, 5 h and weekly) read from the official CLI |
| **Muse Code** | Experimental: limits between sessions through `muse usage --json` |
| **Quota bars** | The card, bar, pace marker and reset the native providers already use, applied to HTTP sources |
| **Tokens and Cost** | Mistral Vibe sessions from the CLI's local store; a model without a rate stays `unpriced` |
| **Installer** | One command: registers the sources, backs up the settings file, optional login item, clean uninstall |

The bridges work on their own. The patches are optional.

## Quick start

```bash
git clone https://github.com/nodarela/agent-usage-bridges.git
cd agent-usage-bridges

python --version                      # 3.10 or newer; nothing to pip install
python install.py --providers mistral,antigravity --start
```

`--start` launches both bridges right away, detached, with no console window. Add `--autostart` to
have them start at login; drop it to keep the machine quiet and start them yourself:

```bash
python install.py --providers mistral,antigravity --start --autostart
```

Run `python install.py` with no flags and it shows the plan, asks once, and starts nothing. `--dry-run`
prints the exact change without writing. Antigravity is never enabled implicitly: name it in
`--providers`.

No git? Use **Code → Download ZIP**, unzip, and run the same commands from that folder.

Then open the app: **Usage → Limits**. `python install.py --status` tells you whether each bridge is
answering; `python install.py --uninstall` removes the entries and the login items.

## What needs a patch

| What you see | Stock `v0.1.13` | Needs |
|---|---|---|
| Both bridges registered as usage sources | yes | nothing |
| Antigravity accounts and windows, as rows | yes | nothing |
| Quota cards with bar, pace and reset for HTTP sources | no | patch 0001 |
| Money and pay-as-you-go fields on those cards | no | patch 0001, plus `--format structured` from the Mistral bridge |
| Mistral Vibe tokens and cost | no | patch 0002 |
| Muse Code limits between sessions | no | patch 0003, experimental |

## Technical limits

- **Muse is experimental.** `muse usage --json` answers `server_sent_no_usage` before the first use
  of a new window, so the view has been exercised on synthetic allowances only.
- **The Mistral billing endpoint is beta.** It is published under "(beta) Billing"; if it changes,
  the bridge reports the failure and keeps the last valid reading, marked `stale`.
- **Antigravity depends on its CLI.** If the format changes, the bridge shows fewer windows (never
  an invented one) and drops a renewal time it cannot read.
- **No inference.** The Antigravity bridge publishes an answer only when `num_turns` and every token
  counter are zero; anything else is discarded, recorded, and blocks further runs until
  `--clear-incident` is run by hand.
- **Verified on Windows 11** against `v0.1.13`; the patches apply cleanly, alone and in sequence.
  Linux and macOS are untested, and macOS has no login item on purpose.

## Tests

101 offline tests, none invoking a real CLI: 34 for the Mistral bridge, 47 for the Antigravity
bridge, 20 for the installer.

```bash
python -m unittest discover -s tests -p "test_*.py"
python -m unittest discover -s bridges/antigravity-quota -p "test_*.py"
python -m unittest discover -s bridges/mistral-quota -p "test_*.py"
```

All data in the examples is synthetic.

## License and credits

MIT, see [LICENSE](LICENSE). The patches modify T3 Code, © T3 Tools Inc., also MIT; its license is in
[`patches/UPSTREAM-LICENSE`](patches/UPSTREAM-LICENSE). Full attributions in [NOTICE.md](NOTICE.md).
