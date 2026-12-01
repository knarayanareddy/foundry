# Playbook: verify (acceptance-criteria behavior checks)

A clean review does not establish that a ticket is complete. This playbook verifies
**delivered behavior** against the ticket — it is run by humans for each merged ticket
and reused as a SKILL.md candidate (Stage 2).

## Steps
1. From a **fresh checkout** of the merged branch/PR head, run the app per README.
2. For **every** acceptance criterion: exercise the behavior and record the **observed
   result** (output, screenshot, response payload) — not an assumption.
3. Include at least one **edge or failure case** per criterion where one exists
   (empty input, duplicate, expired, unauthorized, boundary).
4. Check the **Must not break** list: run the behaviors it names.
5. If the ticket has **sealed acceptance checks** (`evidence/sealed/ticket-<N>.txt`),
   run them yourself as the owner — the agent never saw them, and the runner only
   reports pass/fail. A sealed failure at merge time means the ticket is **not done**.
6. Record results in `evidence/` linked from the ticket/PR. A criterion without an
   observed result is **not met** — say so.

## Evidence format
Per criterion: `criterion → command/journey → expected → observed → pass/fail`.
Redact anything sensitive before it leaves the machine.
