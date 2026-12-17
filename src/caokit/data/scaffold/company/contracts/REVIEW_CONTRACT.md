# Review Contract

## Independence

The task's **Roles** section, approved with the plan, says whether a task is reviewed. When source code is reviewed, the primary reviewer must use a different provider from the authoring worker.

A change to authentication, access rules, secrets, data deletion or CI is always reviewed this way, whatever the plan says. Only the human can waive that review, explicitly, and the waiver is recorded in `.caokit/DECISIONS.md`.

## Required review dimensions

- task-scope compliance,
- correctness,
- tests and validation,
- security and privacy,
- backward compatibility,
- maintainability,
- unnecessary complexity,
- documentation and operational impact,
- unsupported claims in artifacts.

## Severity

- **BLOCKING:** unsafe, incorrect, out of scope, or acceptance criteria cannot pass.
- **MAJOR:** material defect or missing validation that should be resolved first.
- **MINOR:** useful improvement that does not block acceptance.
- **NOTE:** observation or follow-up idea.

## Acceptance table

Every review includes:

```text
| Acceptance check | Result | Evidence |
|---|---|---|
| ... | PASS / FAIL / NOT VERIFIED | path, command, or artifact evidence |
```

The reviewer does not merge, deploy, or silently repair the work. It reports findings to the General.
