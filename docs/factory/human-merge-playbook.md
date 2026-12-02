# Human-merge playbook — how code lands, and why no code lands itself

**Decision of record (2026-12-02):** the factory stays merge-free. There is no
merge command, no runner flag, no policy rule, and no script that merges —
`merge_pr` is in nobody's action set (R-015), the agent's deny list refuses
`gh pr merge` (R-004), and the governance tier table (§2b) lists "merge a PR"
as a tier-3 human action. This document is the *procedure* that replaces the
feature: a human, with eyes open, runs the exact commands below after the
factory has done everything else.

The guarantee this preserves: **a human merges.** Not because a tool checks a
box, but because the only path that ends in a merge is a person typing it.

---

## 1. When a PR is ready to merge

A run ends `pr-opened` when: the agent committed, the scope gate passed
(ticket `## Allowed files` vs the observed diff), checks passed (real or
stubbed, and the run says which), dispositions were recorded, and the push
policy allowed the branch. The PR URL is in the run log, the ledger, and the
ticket comment (including the anchored ledger head hash).

**A PR being open is not a merge signal.** `pr-opened` means "the factory has
done its part and stopped." The human decides.

## 2. Pre-merge checklist (do all of it, in order)

1. **Read the run evidence.** Open the run directory named in the ticket
   comment: `state.json` (journal), `ledger.jsonl` (hash-chained decisions),
   and the anchored ledger head in the ticket. If the ledger does not verify,
   stop — do not merge on unverifiable evidence:
   `python3 -m factory.runner.ledger verify <run-dir>/ledger.jsonl`
   (or `make verify-ledger RUN=<run-id>` for a run in this repo).
2. **Read the diff yourself.** `gh pr diff <n>`. The scope gate proves the
   diff stayed inside `## Allowed files`; it does not prove the diff is right.
   You are the reviewer of record now — the agent's self-review (Qodo-shaped
   findings, dispositions) is input, not a verdict.
3. **Check the budget line.** `state.json` → `budget.charges`: how much did
   this ticket cost? An EXCEEDED charge on a run you are about to merge means
   the run went past its ceiling — read why before merging, or close the PR.
4. **Check the loop-detection line (R-017).** If the run notes mention a loop
   abort, the PR may not exist at all (the run ends needs-help); if it exists
   anyway (e.g. a later stage succeeded), read `detector.summary()` in the
   notes — three identical tool calls is a sign the agent was stuck, and stuck
   agents write stuck code.
5. **Confirm checks are green *and real*.** The run log says `checks: stubbed`
   when the checks command was unavailable. A stubbed run is fine for a demo;
   for a real merge, re-run the real checks locally: `make ci` (or the repo's
   own CI on the PR head).
6. **Confirm the branch is current.** `gh pr view <n> --json mergeable` —
   `mergeable: CONFLICTING` means stop; ask the factory for a fresh run
   against the new base rather than resolving conflicts by hand (a hand
   resolution invalidates the scope-gate evidence).

## 3. The merge (human hands on keyboard)

Squash-merge is the default: the PR is one logical change, and a squashed
commit keeps `git log` readable for the next run's context.

```bash
# 1. Fetch and inspect (never merge blind)
gh pr view <n> --json title,mergeable,headRefName,files
gh pr diff <n> | less

# 2. Merge (squash) — this is THE command, run by a person, on purpose
gh pr merge <n> --squash --delete-branch

# 3. If the repo requires review approval first (recommended):
gh pr review <n> --approve --body "human-reviewed: evidence at <run-dir>, ledger head <hash>"
gh pr merge <n> --squash --delete-branch
```

**Do not** add `--auto` (auto-merge waits for checks and merges without you —
that is the factory merging itself, with extra steps). **Do not** merge via
the web UI if you can run the CLI: the CLI command is in your shell history,
the click is not.

After merging, close the loop:

```bash
# 4. The ticket: comment the merge commit, then close
gh issue close <ticket-n> --comment "merged as <sha> (squash). Run evidence: <run-dir>. Ledger head: <hash>."

# 5. Next tick: the runner sweeps merged/closed tickets and picks the next
#    ready one (existing behaviour — no new code involved).
```

## 4. What must never change

- **No merge in code.** `ACTION_ROLES["merge_pr"]` stays `frozenset()`; the
  policy `merge.never` rule stays; the agent deny list keeps
  `Bash(gh pr merge:*)`; `GhForge` keeps no merge method. Any change to those
  four is a governance amendment (governance §2b tier 3), not a feature.
- **No auto-merge anywhere.** Not `gh pr merge --auto`, not a ruleset
  "auto-merge when green", not a bot that merges on approval. The whole point
  of the tier table is that tier-3 actions have a human in the loop *by
  construction*.
- **No merge on stubbed evidence.** If the run that produced the PR ran with
  stubbed checks/agent/forge, the merge is a demo merge — fine locally, never
  on `main` of a real repo.

## 5. Why this is a feature, not a gap

The OpenJCockpit+ sim's worst failure was an agent looping to a 3600 s timeout
and burning 412k tokens — because nothing in the loop *stopped*. A merge bot
is the same shape of failure at the most expensive moment: the one action
that is hard to undo. Every guard in this factory (journal, ledger, budget,
loop detection, scope gate, policy, roles) exists to make the *human* the
last, best-informed step. This playbook is that step, written down so it is
repeatable, auditable, and — most importantly — never automated.
