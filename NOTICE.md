# Notices and attributions

## T3 Code

The files in `patches/` modify and contain portions of [T3 Code](https://github.com/pingdotgg/t3code),
Copyright (c) 2026 T3 Tools Inc., distributed under the MIT License
(see [`patches/UPSTREAM-LICENSE`](patches/UPSTREAM-LICENSE)). They apply to tag `v0.1.13`
(commit `bc0f04da94f64b5e487c598761a43b4cf06b2ac9`).

HTTP usage sources are an upstream feature. These patches change how they are displayed and extend
their payload; they do not introduce the mechanism.

"T3 Code", "T3" and related logos are trademarks of T3 Tools Inc. and are not covered by the MIT
License. This repository ships no T3 brand assets. If you distribute a build that includes these
patches, follow the upstream `TRADEMARK.md`: use your own name and icons and state clearly that it is
unofficial.

## Mistral AI

No Mistral code is included. The bridge calls a published billing endpoint and, only with
`--key-source vibe-keyring`, imports the keyring helper of an installed
[Mistral Vibe](https://github.com/mistralai/mistral-vibe) CLI (Apache-2.0, Copyright Mistral AI) at
run time. The usage reader parses the session files that CLI writes. "Mistral" and "Mistral Vibe"
are trademarks of their owner. No Mistral logos are included.

## Meta

No Meta code is included. Patch 0003 runs the user's installed Muse Code CLI. "Muse Code" is a
trademark of its owner.

## Google and Antigravity

No Google code is included. The Antigravity bridge runs the command of the user's own Antigravity
installation, `agy -p "/usage" --output-format json`, and reads only its standard output. It does not
call an internal Google endpoint, does not restore the reader that T3 Code retired in `v0.1.13`, and
writes nothing to the provider's account. "Antigravity", "Gemini" and related names and logos are
trademarks of Google and are not covered by the MIT License; none of their logos are included here.

Nothing in this repository has been authorised, sponsored or endorsed by Google, and no such
approval is implied. Automation around a vendor CLI can still conflict with the provider's terms:
check the terms that apply to your account.

## Prior work consulted

Studied while designing; no code was copied from them:

- T3 Code pull requests #23380 and #32973 (Mistral usage reading and cost provenance)
- [iglo-tech/iglo.code](https://github.com/iglo-tech/iglo.code) pull request #69

## Authorship

Maintained by nodarela. Written with AI coding assistants (Mistral Vibe, Anthropic Claude, OpenAI
Codex and Google Gemini) under human direction. Co-author trailers are kept in the patch commit
messages.
