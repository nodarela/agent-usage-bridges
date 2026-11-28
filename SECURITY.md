# Security

Report vulnerabilities privately through GitHub's "Report a vulnerability" button in the Security tab.
Do not include API keys, tokens or real billing figures in any report.

## How the Mistral bridge behaves

- Binds to `127.0.0.1` and rejects requests whose `Host` header is not loopback.
- Sends your API key only to `https://api.mistral.ai`, and follows no redirects.
- Never writes, logs or serves the key. Logs hold status codes and timings.
- `/usage` is readable by any local process unless you create `usage-auth.txt` in the state
  directory. An empty or unreadable file refuses every request.
- Stopping the bridge requires a random token written to the state directory at start.

## How the Antigravity bridge behaves

- Binds to `127.0.0.1` and serves `/usage` and `/health` only; anything else is a 404.
- Runs one fixed command, `agy -p "/usage" --output-format json`, with an argument list,
  `shell=False`, no stdin and no visible console. It never accepts a command from the network.
- Reads only that command's standard output; errors report the exit code and never relay the CLI's
  stderr.
- A response carrying a turn or a token above zero is discarded and blocks further runs until
  `--clear-incident`. The marker lives in the state directory.
- Stopping the bridge requires a random token written to the state directory at start, and the
  listener checks that the process on the port is this exact script before it stops anything.

## How the installer behaves

- Reads and writes exactly one file: your `settings.json`. It copies it first and replaces it
  atomically; the backup path is printed.
- Changes one key, `usageLimitSources`, and leaves every other key untouched.
- Never reads an API key, never starts a network request except to the loopback `/health` of the
  bridges it registered, and never modifies the bridges or the app installation.

