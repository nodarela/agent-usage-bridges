# The command the Antigravity bridge runs

```bash
agy -p "/usage" --output-format json
```

Print mode, one prompt, and a JSON answer. The point of using it is that it reports the allowance
buckets **without starting an agent turn**: `num_turns` is `0` and the token counters are zero.
That is what the bridge verifies before showing anything.

## Shape observed

```json
{
  "num_turns": 0,
  "usage": {
    "input_tokens": 0,
    "output_tokens": 0,
    "thinking_tokens": 0,
    "cache_read_tokens": 0,
    "total_tokens": 0
  },
  "command": {
    "name": "usage",
    "data": {
      "groups": [
        {
          "name": "Gemini Models",
          "buckets": [
            { "id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.42,
              "reset_time": "2027-02-12T00:46:51Z" },
            { "id": "gemini-5h", "window": "5h", "remaining_fraction": 0.9,
              "reset_time": "2026-11-27T23:03:38Z" }
          ]
        }
      ]
    }
  }
}
```

| Field | Used as |
|---|---|
| `command.name` | Must be `usage`; anything else is refused |
| `num_turns` | Must be the integer `0`, not `false`, not `0.0`, not `"0"` |
| `usage.*_tokens` | Must be present, numeric, finite and `0` |
| `groups[].name` | Account label, with a trailing `models` removed |
| `buckets[].window` | `5h` → `session`, `weekly` → `weekly` |
| `buckets[].remaining_fraction` | `usedPercent = (1 − fraction) × 100` |
| `buckets[].reset_time` | `resetsAt`; the epoch means "no renewal" and is omitted |

The example above is synthetic. The file next to this document,
[`../bridges/antigravity-quota/examples/usage.synthetic.json`](../bridges/antigravity-quota/examples/usage.synthetic.json),
is the same shape and is what the bridge's tests feed it.

## Why the checks are strict

Running `/usage` through a shell that rewrites arguments turned `/usage` into
`C:/Program Files/Git/usage` once. The CLI took it as a prompt and spent a real turn. From that
accident, three rules:

1. The command is invoked as an argument list with `shell=False`; `argv_is_safe` rejects anything
   that looks like a converted path.
2. A response with a turn or a token above zero is not "probably fine": it is discarded, recorded,
   and the CLI is blocked until someone clears the incident by hand.
3. A missing value is never a zero. A window without a fraction is dropped and the label says so.

## Using it responsibly

The command is the vendor's own, run against the user's own installation, and it spends no quota by
design. Automation around it can still conflict with the provider's terms, and the provider can
change the format, gate the command or withdraw it. Check the terms that apply to your account, and
remember that **everything here is at your own responsibility**. This project is not authorised,
sponsored or endorsed by Google.
