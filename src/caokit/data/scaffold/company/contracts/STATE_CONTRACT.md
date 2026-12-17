# State Contract

Allowed task states:

```text
PROPOSED
APPROVED
ASSIGNED
IN_PROGRESS
BLOCKED
REVIEW_READY
CHANGES_REQUESTED
ACCEPTED
CANCELLED
FAILED
```

## Transitions

- `PROPOSED -> APPROVED` requires the human or an already authorized backlog rule.
- `PROPOSED -> APPROVED` also happens under the fast-path rule in the captain's Routing section (task needs at most two agents and meets none of the plan-path conditions); record it in `.caokit/DECISIONS.md` as approved under the fast-path rule.
- `APPROVED -> ASSIGNED` requires an owner profile and artifact path.
- `ASSIGNED -> IN_PROGRESS` begins when the worker starts.
- `IN_PROGRESS -> BLOCKED` requires a recorded blocker and requested decision.
- `IN_PROGRESS -> REVIEW_READY` requires deliverables and validation evidence.
- `REVIEW_READY -> CHANGES_REQUESTED` requires review findings.
- `REVIEW_READY -> ACCEPTED` requires all mandatory acceptance checks to pass and any required human approval, or the human's merge (next line).
- The human merging the task's pull request or branch, with no further comments, is acceptance. Record the merge as the approval in `.caokit/DECISIONS.md`, and record any check that had not passed as waived, not passed. Open `BLOCKING` or `MAJOR` findings, an unreported contract breach, or a missing required review must be listed and confirmed first. A task with nothing to merge needs an explicit "accept". `caokit tasks` applies this rule itself to a merged `REVIEW_READY` task whose `Review` line is `CLEAN` for the merged commit, or `SKIPPED`.
- Any active state may become `CANCELLED` by the human.
- `FAILED` requires a failure record and preserved partial artifacts.

A task must never be marked `ACCEPTED` only because a worker said it completed.
