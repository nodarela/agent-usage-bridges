<p align="center">
  <img src="assets/nodarela-logo-horizontal.svg" alt="NODARELA" width="520">
</p>

<h1 align="center">Agent Usage Bridges</h1>

<p align="center">See what your coding agents have left, without guessing.</p>

> **Unofficial.** This project is not affiliated with, endorsed by, or maintained by
> T3 Tools Inc., Mistral AI or Meta. Product names are used only to say what each piece works with.

<p align="center">
  <img src="assets/quota-cards-illustration.svg" alt="Quota cards for Codex, Claude, Mistral Vibe and Muse Code with synthetic data" width="820">
</p>

<p align="center"><sub>The patched Limits view, illustrated with synthetic data. Each provider keeps the
app's own colour; Mistral money details need <code>--format structured</code> and patch 0001.</sub></p>

## What is here

| Piece | What it does | Needs |
|---|---|---|
| [Mistral quota bridge](bridges/mistral-quota/) | Serves your Mistral budget as a local HTTP usage source | Python 3.10+ and your own API key |
| [Patch 0001: quota cards](patches/) | HTTP usage sources get the same cards as native providers, with money and pay-as-you-go | T3 Code source, `v0.1.13` |
| [Patch 0002: Vibe token usage](patches/) | Reads Mistral Vibe's local session store into the Tokens and Cost views | Patch 0001 |
| [Patch 0003: Muse limits](patches/) | Shows Muse Code limits between sessions via `muse usage --json` | T3 Code source, `v0.1.13` |

The bridge works on its own. The patches are optional.

## Principles

- **Unknown is not zero.** A missing percentage, amount or currency is shown as missing.
- **No inference.** Nothing here sends a prompt or starts a model turn.
- **Local first.** Credentials stay on your machine; the bridge listens on loopback only.
- **Estimates are labelled.** Derived money says `derived from %`; subscription budgets are never
  mixed with API-price estimates.

## Quick start (no account needed)

```bash
python bridges/mistral-quota/mistral_quota_bridge.py --demo
```

Open <http://127.0.0.1:8790/usage>, or add that URL as an HTTP usage source in the app
(see [`examples/t3-settings.example.json`](examples/t3-settings.example.json)).
For real data, follow the [bridge guide](bridges/mistral-quota/).

## Verification status

| Piece | Checked | Not checked |
|---|---|---|
| Bridge | 34 offline tests; demo mode on Windows 11; both payload formats decode with the unmodified `v0.1.13` contract | This public version against the live API; Linux and macOS |
| Patches | Apply cleanly to `v0.1.13`; targeted tests, upstream format and lint hooks, monorepo type check | Browser tests; regenerating translation catalogs |
| Muse limits | Synthetic allowances | A live allowance |

## Examples

All data in this repository is synthetic.

| File | Use |
|---|---|
| `bridges/mistral-quota/examples/` | A budget response and both payloads the bridge produces from it |
| `examples/make-vibe-store.mjs` | Writes a fake Vibe session store to try patch 0002 |
| `examples/muse-usage.synthetic.json` | Shape of `muse usage --json` read by patch 0003 |
| `examples/t3-settings.example.json` | A usage source entry |

## License and credits

MIT, see [LICENSE](LICENSE). The patches modify T3 Code, © T3 Tools Inc., also MIT; its license is in
[`patches/UPSTREAM-LICENSE`](patches/UPSTREAM-LICENSE). Full attributions in [NOTICE.md](NOTICE.md).
