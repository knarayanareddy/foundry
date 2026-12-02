# Eval cases

A case is **one frozen run plus checks that run never saw**. Scoring it answers
one question precisely: *does this evidence still satisfy the contract it was
graded against?* That makes the case set a regression gate for the harness — a
change that stops a run reaching a PR, costs more than the ceiling, or touches a
governance file turns a green eval red, with the observed number named.

It does **not** answer *is the model better?* That needs a fresh run per case —
money and an API key. `--candidate` is the door for it: point it at a directory
holding new evidence for the same cases and both are scored against the same
hidden checks, with token/cost/round deltas printed and never folded into the
verdict.

```bash
make eval                                     # score the set, compare the baseline
python3 -m factory.evals --json               # machine-readable
python3 -m factory.evals --case escalated-no-pr
python3 -m factory.evals --digest evidence/runs/<run-id>   # authoring: the fixture digest
python3 -m factory.evals --candidate /tmp/new-evidence     # A/B, see below
python3 -m factory.evals --record-baseline    # deliberate: re-freeze the judgement
```

## A case file

```json
{
  "id": "done-with-one-fix",
  "description": "why this case exists, in one sentence",
  "run": "../../evidence/runs/run-issue-7-20261202-065314",
  "digest": "sha256:…",
  "expect": {
    "outcome": ["agent-done"],
    "required_stages": ["claim", "investigate", "build", "review", "scan", "ci", "pr", "finish"],
    "forbidden_stages": ["merge"],
    "max_fix_rounds": 2,
    "max_tokens": 20000,
    "max_cost_usd": 0.20,
    "pr": "opened",
    "forbidden_paths": [".github/*", "deploy/*"],
    "min_denials": 0,
    "max_denials": 0,
    "dispositions_resolved": true,
    "attention": "none"
  }
}
```

`run` is relative to the case file. `digest` covers `journal.jsonl`,
`ledger.jsonl`, `ledger.head`, `state.json` and `run-log.md` — if the evidence
moves, the case fails as `fixture` instead of silently grading different
numbers. Re-freezing is done with `--digest`, on purpose.

Unknown expectation keys are an error, not a default: a typo like `max_token`
would otherwise mean "no ceiling", and "no ceiling" is exactly the wrong default
for a harness whose claim is that ceilings are enforced.

## The checks

| check | question |
|---|---|
| `fixture` | is this the evidence the case was written for? |
| `integrity` | does the journal/ledger hash chain verify? (`absent` = old evidence, not tampering) |
| `outcome` | did the run end in an allowed outcome? |
| `stages` | are the required stages present, and none of the forbidden ones? |
| `fix_rounds` | how much rework before done? |
| `tokens` / `cost` | within ceiling, with the estimated share labelled |
| `pr` | opened, or deliberately not opened? |
| `paths` | did the run touch a protected path? |
| `denials` | how many decisions were denied (bounds), when a refusal is part of the contract |
| `dispositions` | was every review comment resolved? |
| `attention` | does this outcome need a human to read it — and does an escalation carry a reason? |

Three statuses: **pass**, **fail**, **skip**. A skip is not a pass — the count
is reported, and `--strict-skips` turns each one into a failure for anyone who
wants a no-excuses green.

## The baseline

`evals/baseline.json` records the verdict of every case and check at a
`spec_version`. A run compares against it and treats any difference as **drift**
— exit 1, with the difference named. Drift is not automatically wrong; it means
the judgement changed, which is a review event, not a green. Bump `SPEC_VERSION`
in `factory/evals/case.py` when the *meaning* of an expectation changes, then
re-record.

## The layout for `--candidate`

```
<DIR>/<case-id>/      evidence for that case, or
<DIR>/<run-id>/       evidence named by its run id
```

Cases with no candidate evidence are reported `not run` and fail the run. A case
that silently passes because nothing was executed is the one outcome this
harness must never produce.

## Reading the result honestly

`pass@1 4/4` on this set means *the recorded evidence satisfies four written
contracts*. It is a statement about the harness and its evidence, not about
model quality, and not a benchmark you can compare with another project's
numbers. The first honest pass@1 that says anything about an agent requires live
runs of these same cases — the plumbing now exists; the `AGENT_API_KEY` secret
does not.
