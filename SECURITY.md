# Security Policy

## Reporting a vulnerability

If you find a security vulnerability in NexusPanel, **please do not open a
public GitHub issue.**

Instead, report it privately:

- Open a **private security advisory** on the GitHub repository (the
  "Security" tab → "Report a vulnerability"), **or**
- Contact the maintainer privately out of band.

Public issues for security bugs put every deployment at risk before a fix
exists. Keep reports private.

### What to include in a report

A good report helps us reproduce and fix the issue quickly. Please include:

- A clear description of the vulnerability and its impact.
- Step-by-step reproduction, including the request path, payload, or
  configuration needed to trigger it.
- The affected version / commit, and the environment you tested in
  (self-hosted, single-instance, behind Traefik, etc.).
- Any relevant logs, stack traces, or screenshots — redact secrets and
  operator-specific hostnames first.
- Your assessment of who could exploit it (unauthenticated user, panel member,
  org owner, host operator) and what it would let them do.

## Supported versions

NexusPanel is under active development and only the **current `main` branch**
receives security fixes. There are no separate maintenance or LTS releases —
update your deployment to the latest `main` before reporting.

## Security model and known limitations

NexusPanel runs game-server containers on the host and drives the Docker
daemon through a docker-socket-proxy that mounts the host unix socket
read-only and exposes a scoped subset of the API. The proxy reduces the API
surface but does **not** prevent escape: a backend compromise is equivalent
to host root, because a privileged container with `/` mounted can be created
through the proxy.

The full security model — authentication, container hardening, RCON, port
binding, billing, backups, and the known limitations that are inherent to a
self-hosted game-server panel — is documented in [docs/SECURITY.md](docs/SECURITY.md).
Please read it before reporting, so you know what is already covered and what
is a known, accepted limitation.

## License

NexusPanel is licensed under AGPL-3.0 — see [LICENSE](LICENSE).