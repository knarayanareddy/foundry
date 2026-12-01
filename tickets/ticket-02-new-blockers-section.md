# Digest: flag blockers that are new since the last digest

## What/Why
A daily digest repeats every blocker every day until someone fixes it, so the
genuinely *new* problems get lost in the repeat noise. Team leads asked for a
clear "new since last digest" signal.

## Acceptance criteria
- [ ] When a digest is generated, blockers whose text did not appear in the most
      recent previous digest (if any) are collected into a leading
      "🚨 New blockers" section, each attributed to its author
- [ ] Repeat blockers still appear in their normal place in the digest
      (the new section is additive, not a replacement)
- [ ] With no previous digest on record (first run), the section is omitted
      entirely — no "all blockers are new" noise
- [ ] Identical blocker text is treated as the same blocker across days
      (whitespace-normalized comparison)
- [ ] Empty-input behavior is unchanged (house rule 1)

## Must not break
- Existing digest format for all non-new-blocker content (tests pin field order)
- `save_digest`/`latest_digest` storage contract
- All existing tests

## Allowed files
- pulse/digest.py
- pulse/jobs.py
- pulse/store.py
- tests/
