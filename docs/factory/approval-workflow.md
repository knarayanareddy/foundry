# Approval workflow — Qodo Workflows rule, guards, and the prediction experiment

Day-14 deliverable. The factory's own gates decide *when the runner may finish*;
this layer decides *when Qodo marks a PR approved* — and, critically, when a
**guard refuses even a clean PR**. Status: **configured offline; activation and
the experiment require the live repo** (owner actions listed at the end).

## 1. The approval rule (Qodo Workflows portal)

| Field | Value |
|---|---|
| Name | `foundry-approval` |
| Conditions | Review completed **and** no findings at **Medium or higher** across *all* categories/types (Low stays visible — never narrow the rule to Bugs, or findings get dismissed by reframing) |
| Action | Add the `Qodo approved` label. Auto-approve: **off** initially (the human merge is the point); enable admin-confirmed auto-approve as `qodo-bot` only after the experiment below passes twice |
| Scope | This repository only |
| Requires | Workspace portal admin rights. **If the trial account lacks them: this section + the guard + the experiment are documented-as-intended and marked INCOMPLETE** — explicitly sanctioned by the hackathon rules; fabricating a portal screenshot is not. |

Label to create in the repo first: `Qodo approved` (color, e.g. `#0e8a16`).
`scripts/setup-repo.sh` will pick it up if added to its label list before push
(see §5 note).

## 2. The guard (Approval guards, workspace-wide)

Guard the path that matters most to *this* repo: **`factory/**`**.

Rationale: a PR that rewrites the factory's own gates must never receive an
auto-approval signal, no matter how clean its review — the guard fires *even
when* the rule matches. `pulse/auth.py` is the second candidate; one guard is
the Day-14 minimum, and `factory/**` is the one that demonstrates the
self-modification risk the whole governance model exists for.

Predicted behavior (to be confirmed by the experiment):
- PR touching `factory/**`, clean review → rule matches, **guard blocks** the
  label and any approval. Observed outcome must show *no* `Qodo approved`.
- PR outside the guard, clean review → label appears.

## 3. Two-prediction experiment (protocol)

Run on the first two factory PRs after activation. Write predictions **before**
the review completes, timestamped (commit the predictions file, then run).

| # | PR | Prediction (written before review) | Observed: review? label? | Match? |
|---|---|---|---|---|
| P1 | a Pulse ticket PR (outside guard) | clean review → `Qodo approved` label, no approval (auto-approve off) | _pending_ | _pending_ |
| P2 | a `factory/**`-touching ticket PR (inside guard) | clean review → **no label** (guard precedence) | _pending_ | _pending_ |

Rules of the experiment:
1. Both PRs must get **complete reviews covering head SHA** (skipped/tiny PRs
   can't be approved — Qodo may skip typo-only diffs; don't game it).
2. Fix valid findings normally; **never weaken the rule or guard to make a
   prediction "match"** — a wrong prediction is data, not a defect.
3. Record the comparison in `evidence/approval/experiment-<date>.md` with links
   to both PRs, the review comments, and the label state at observation time.
4. The Day-10/pipeline diagram gets the approval step only after the experiment
   has been run at least once (diagram honesty: no unobserved steps).

## 4. Interaction with the runner's own gates

The runner finishes on `agent-done` when *its* gate is met (no open High/Medium
blockers, review completed on head SHA). The Qodo approval label is **orthogonal
and additive**: it is the forge-side confirmation a human reads before merging.
The runner never waits for, checks, or acts on the approval label — there is no
merge path, and there must not be an "approved ⇒ merge" path either.

## 5. Owner activation checklist (live repo, ~10 min)

1. Create the `Qodo approved` label (or add it to `setup-repo.sh` label list).
2. Qodo portal → Workflows → new rule per §1 (or record the INCOMPLETE note).
3. Approval guards → add `factory/**` per §2.
4. Post ticket-01 (outside guard) and one `factory/**`-touching ticket (inside
   guard); write predictions in the experiment file **before** reviews complete.
5. Observe, record, fix-if-wrong-prediction, never weaken.
