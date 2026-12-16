# <TASK-ID>: <Title>

- **State:** PROPOSED
- **Owner role:** <role, e.g. `engineer`; the General resolves it via ROSTER.md>
- **Reviewer role:** <role `inspector` (its tool must differ from the owner's for source changes), or `none` when Roles skips it>
- **Branch:** none
- **Commit:** none
- **Review:** PENDING
- **Depends on:** <TASK-NNNN, TASK-NNNN, or `none`; the task is blocked until each is ACCEPTED>
- **Created:** <YYYY-MM-DD>
- **Approved by human:** <date and how, filled in only after approval>

## Objective

<One concrete, observable outcome.>

## Inputs

- <file, artifact, decision, or source>

## Allowed paths

- <file or directory the worker may modify; prefer files>

## Forbidden paths and actions

- <path or action>

## Deliverables

- `<exact artifact path>`
- <source change, when authorized>

## Roles

One row for every role in `.caokit/ROSTER.md`, custom roles too. Approving the plan approves these choices; changing one later needs the human's approval.

| Role | Included or skipped | Why |
|---|---|---|
| `engineer` | <included or skipped> | <one line> |
| `scout` | <included or skipped> | <one line> |
| `inspector` | <included or skipped> | <one line> |

- **Review floor applies** (authentication, access rules, secrets, data deletion or CI): <yes | no>
- **Review waived by the human:** <NONE, or their words and the date, also recorded in `.caokit/DECISIONS.md`>

## Acceptance checks (human must confirm)

Leave out checks that only a skipped role could satisfy.

- [ ] <observable criterion>
- [ ] <observable criterion>

## Authorised validation commands

The engineer and the reviewer may run exactly these commands, and nothing else: no deletes, no cleanup, no installs, no state-changing git commands. The engineer must run them before reporting `COMPLETED`; the reviewer re-runs them independently. Both paste the real output in a **Commands run** section. Prefer commands that leave no generated files behind (for Python: `python3 -B -m unittest ...`).

```bash
<command>
git status --short
```

## Team plan

Filled in by the captain, with an estimate for every agent including the captain. On the plan path the human approves this section before anything launches. Cost is a rough range of fresh tokens (input + output + cache writes, no cache reads) with a low/med/high label and a few words of basis. Mark the path taken: **Path:** FAST | PLAN

| Sub-task | Depends on | Agent (profile/role) | Why this agent | Parallel with | Est. cost |
|---|---|---|---|---|---|
| <sub-task> | <ids or NONE> | <agent> | <reason> | <ids or NONE> | <tokens or low/med/high> |

- **Total agents:** <n> (fast path: at most 2)
- **Plan-path triggers hit:** <auth/access/secrets/CI | data | dependency | external | ambiguity | skipped default role | >2 agents | NONE>
- **Clarification rounds so far:** 0

## Approval boundary

The human must approve before:

- <action>

## Dependencies

- <task or decision, or NONE>

## Open questions

- <anything the General could not determine from the repository, or NONE>

## Callback format

Use the standard callback in `.caokit/contracts/COMMUNICATION_CONTRACT.md`.
