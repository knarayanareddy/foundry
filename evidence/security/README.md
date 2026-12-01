# evidence/security/ — scan records & dispositions

Process (playbook: `factory/playbooks/security.md`):

1. **Scan.** Arnica (hackathon partner) over the repo; other scanners as added.
   Record the command/version and the raw report here as `scan-<date>-<tool>.json`
   (or `.md`). Re-scans get new files — never overwrite history.
2. **Triage.** Every finding gets a disposition with a concrete reason:
   `fix` / `investigate-further` / `dismiss (reason)`. Dismissals are reviewed
   like code. A scanner finding is a lead, not a confirmed vulnerability.
3. **Record.** `dispositions-<date>.md`: finding id → disposition → reason →
   evidence (test added, code ref, or why-dismissed).
4. **Never** plant a vulnerability or a real secret to produce a scan screenshot.

Status: **process defined; first scan pending repo creation** (Stage 1.1,
runbook §2). Honest INCOMPLETE until a real scan record exists here.
