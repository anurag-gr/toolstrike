# Security policy

## Reporting a vulnerability

Please **don't open a public issue** for a security problem in ToolStrike.

Use GitHub's private reporting instead: go to the **Security** tab of this repository and click
**Report a vulnerability**. Include:

- what you found and where (file and line, or the command that triggers it)
- the version (`git rev-parse HEAD` or the release tag)
- a minimal way to reproduce it
- the impact as you see it

You'll get an acknowledgement as soon as it's seen, and a fix or a decision is tracked in the private
advisory until it's published.

## Scope

In scope: the path mapper, the policy compiler, the execution harness and the viewer.

Out of scope: vulnerabilities in third-party software that ToolStrike only detects, tests against or depends on.
Report those upstream.

## Supported versions

Security fixes go to the latest release on `main`.
