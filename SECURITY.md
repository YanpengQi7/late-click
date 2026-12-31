# Security

## What handles secrets

The fault proxy (`lateclick/proxy.py`) sits between an agent and a real model server, so API keys pass through it.

- It must never log them. Header values, query strings and bodies are not written anywhere. The log keeps a hash of each
  body, and error messages are cut down to their type.
- The path of a request is logged. Send a key in a header, never as part of the path.
- Between the agent and the proxy the traffic is plain http. The proxy listens on 127.0.0.1 unless you say otherwise.
  On another address others in the network can use it and read the keys.
- Use a test key.

## What runs other people's code

The bridges run third-party agents in a sandbox with loopback connections only. See `lateclick/bridges/*.sb`.

## Report a problem

Report it privately. Open the Security tab of the repository on GitHub and choose "Report a vulnerability". This opens a
security advisory that only the maintainers can read. Do not open a public issue.

Examples that belong there: a key or a request body in a log, a way for a web page to control the proxy, a way out of a
sandbox profile. Say what you ran and what you saw. Do not include a real key.

A problem in a third-party agent belongs to that project, by its own security policy.
