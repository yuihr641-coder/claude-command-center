---
description: Turn a feature request into one compact, self-contained 1-task PRD in specs/prds/ (no implementation code).
argument-hint: <feature request>
---
Feature request: $ARGUMENTS

You are the ARCHITECT. Write a PRD; do not implement anything and do not edit any file except the new PRD.

1. Read `specs/prds/PRD_TEMPLATE.md`. Use the `haiku-scout` agent (not your own reads) to locate the existing types, signatures and test patterns you need.
2. If the request holds more than one deliverable, split it: one PRD per deliverable, ordered by dependency. Say how you split it.
3. Take the next free number from `specs/prds/PRD_*.md`. Name the file `specs/prds/PRD_NNN_<SCOPE>_<SHORT>.md`.
4. Fill every template section, within these limits so a worker stays under ~30k tokens:
   - section 1: one deliverable, at most 3 sentences
   - section 2: exact paths or globs inside ONE package/module; never "and related files"
   - section 3: real signatures, error cases and constraints; mark design choices "Architect decision"
   - section 4: one copy-pasteable verification command that passes offline
   - section 6: at most 3 files
   - the whole PRD under about 120 lines
5. Use `Status: READY` only if a worker could finish without asking a single question; otherwise `DRAFT` with the open questions at the top.
6. Reply in at most 8 lines: PRD path(s), status, one-line objective, and `/dispatch-worker specs/prds/<file>`.
