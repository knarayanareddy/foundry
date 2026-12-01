# Security policy

## Reporting a vulnerability

Please **do not** open a public issue for security vulnerabilities.
Email the repository owner directly (see GitHub profile) with:

- a description of the issue and its impact,
- steps to reproduce (PoC welcome),
- affected paths/commits if known.

We aim to acknowledge within 7 days and to ship a fix or a documented disposition
(fix / investigate-further / dismiss-with-reason — see `factory/playbooks/security.md`)
for valid reports. Scanner findings follow the same disposition contract; every
disposition is reviewed like code.

## What we consider in scope

- Pulse (`pulse/`): auth bypass, injection, secrets exposure, data-loss paths.
- The factory harness (`factory/`): anything that lets an agent push/merge/call the
  forge it shouldn't, or that leaks secrets into evidence.

## Out of scope

- Denial-of-service against local dev instances; social engineering of the owner;
  findings in dependencies without a demonstrated path in this repo.

## Posture summary

Untrusted-input rules, secret handling, guarded paths, and server-side merge
enforcement are documented in `docs/factory/governance.md`. This file is itself a
guarded path: changes require human review.
