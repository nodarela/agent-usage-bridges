# Patches for T3 Code `v0.1.13`

Unofficial changes to the [T3 Code](https://github.com/pingdotgg/t3code) source. They are published
as patches, not as a fork: no upstream branding is redistributed and you build your own copy.

| Patch | Contents | Depends on |
|---|---|---|
| `0001` | Quota cards for HTTP usage sources; optional `amount`, `payg` and `provider` fields; `mistral` usage provider | none |
| `0002` | Token usage from the Mistral Vibe session store | `0001` |
| `0003` | Muse limits between sessions through `muse usage --json` | none |

## Apply

```bash
git clone --depth 1 --branch v0.1.13 https://github.com/pingdotgg/t3code
cd t3code
git switch -c usage-patches
git am ../agent-usage-bridges/patches/t3code-v0.1.13/0001-*.patch
git am ../agent-usage-bridges/patches/t3code-v0.1.13/0002-*.patch   # optional, needs 0001
git am ../agent-usage-bridges/patches/t3code-v0.1.13/0003-*.patch   # optional, standalone
```

Then install dependencies and build following the upstream documentation, with the Node and pnpm
versions pinned by that tag. Check with `pnpm typecheck`.

Back up your app data before running a modified build against it. These patches add no database
migrations.

## Known limits

- Written against `v0.1.13`; later versions will need the patches rebased.
- New interface strings use `gt()` and appear in English until the translation catalogs are
  regenerated.
- Browser tests were not run.
- Vibe usage: model attribution is per session (the journal has no per-call model); a call without a
  valid timestamp is dated at the session start; Vibe reports no cost, so cost is an estimate from the
  rate table or `Unpriced`. The reader uses `VIBE_HOME`, else `~/.vibe`. The session store is an
  internal format of the Vibe CLI and may change.
- Muse limits: tested with synthetic data only.

## Contributing upstream

The upstream contribution policy asks for bug fixes and declines new features and providers from
people outside its team, so these patches are not submitted as pull requests.
