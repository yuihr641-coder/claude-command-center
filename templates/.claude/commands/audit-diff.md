---
description: Audit the current diff (or a branch, or a PRD's worker diff) with the read-only sonnet-auditor agent and return its findings table and verdict.
argument-hint: [PRD path | branch | commit range]
---
Target: $ARGUMENTS   (empty means the working tree plus the current branch against its base)

1. Work out the diff scope:
   - a PRD path: the diff of its worker branch `wt/prd-NNN` against the base branch if that branch exists, else the working tree
   - a branch: `git diff <base>...<branch>`
   - a commit range: that range
   - empty: `git diff <base>...HEAD` plus uncommitted changes
2. Launch ONE `sonnet-auditor` with the scope and, if given, the PRD path. Do not read the diff yourself.
3. Relay its table unchanged, then its VERDICT line. For FIX FIRST or BLOCK, add one line naming who should fix it: a new `sonnet-coder` with the same PRD, or me.
