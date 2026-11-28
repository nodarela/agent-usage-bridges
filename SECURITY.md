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
