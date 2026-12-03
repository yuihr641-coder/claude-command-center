# PRD_NNN: <SHORT_NAME>

Status: DRAFT | READY | IN PROGRESS | DONE · Scope: `<package or module>` · Branch: `wt/prd-NNN`
Budget: one worker, one fresh session, under ~30k tokens. Read ONLY `CLAUDE.md`, this file and the
files listed in sections 2 and 6.

## 1. Single objective
One concrete deliverable in one to three sentences. If you need "and", split the PRD.

## 2. Exact files allowed to touch
- `<path/to/module>/...`
- `<path/to/tests>/...`

Anything else is out of bounds. If the task cannot be done inside this list, stop and report why.

## 3. Technical spec and constraints
- Public API (real signatures):
  ```
  <signatures>
  ```
- Behaviour, edge cases and error handling.
- Constraints: performance budget, memory or allocation rules, security rules, compatibility.
- Architect decision: <any design choice the worker must not revisit>

## 4. Exact verification command
```
<one command that passes offline, e.g. cargo test -p <crate> | npm test -- <path> | pytest tests/<file> | go test ./<pkg>/...>
```

## 5. Done criteria
- [ ] The verification command passes, unmodified.
- [ ] Every item in section 3 has a test that would fail without it.
- [ ] No file outside section 2 changed (`git diff --stat`).
- [ ] Committed on the PRD branch as `feat(<scope>): <objective> (PRD_NNN)`.

## 6. Context to read (max 3 files, optional)
- `<path>`: why

## 7. Out of scope
- What a helpful worker might be tempted to do but must not.

## Report (worker reply, max 10 lines)
Files changed · verification result (pass counts or the first error verbatim) · open questions.
