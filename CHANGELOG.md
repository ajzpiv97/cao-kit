# Changelog

## v0.3.0 (in development)

Pre-releases (`0.3.0.devN`) are published to PyPI; install one with `uv tool install --prerelease allow caokit`.

### Added
- `caokit launch --pet`, or `caokit pet` for a session that already runs, puts a small general on your desktop. It calls you when the General has a question, is done or something failed, lets you answer from its bubble, and opens the terminal that shows the session. It never sends while the General has a draft in its input box. You can use your own drawings. The first start builds its window, which needs Apple's command line tools.
- `.caokit/TASKS.md` lists the open tasks. caokit writes it from the task files at `caokit launch`, `caokit restart` and `caokit tasks`, and through a hook each time a Claude General saves a file, which also tells the General when a task file has no valid state. `BACKLOG.md` now holds only notes and starts with "Resume here"; `caokit launch` says when it gets long. An existing `BACKLOG.md` is not changed. Run `caokit install` again and restart running sessions.
- `caokit cleanup` deletes the folders of finished workers and the `cao/*` branches you merged. It lists them and asks first; `--dry-run` only lists and `--yes` does not ask. Folders with unsaved files or a `.env*` file are kept unless you name them with `--only ID --discard`. Unmerged branches and running workers are never touched.
- `caokit restart` stops the session and launches it again. It deletes nothing.
- `--dry-run` for `caokit stop`, `caokit restart` and `caokit cleanup` shows what would happen and changes nothing.
- `caokit launch` lists kept folders with unsaved work and tells the General, which can have a new engineer continue it.
- `caokit mcp use ROLE NAME [--only TOOL,...]` gives a Claude role a server you already have in Claude Code, such as the claude.ai Google Drive connector, or only some of its tools (#18). It writes `claude_servers = ["NAME", "NAME/tool"]` under `[roles.<role>]`, in the user-level config or a project's. Only what is listed can be called. The role is then started as a Claude Code agent that `caokit install` writes to `~/.claude/agents/`; a file there that caokit did not write is never replaced. Other workers start as before. Run `caokit install` again afterwards.
- `tools = ["web_fetch"]` under `[roles.<role>]` gives a role web search and page reading, in the user-level config or a project's (#18). Nothing else can be added this way. A project's list replaces the user-level one. `caokit install` warns about it and `ROSTER.md` shows it in a new `Extra tools` column. Run `caokit install` again afterwards.
- `caokit mcp list|add|remove` gives a role extra MCP servers, which fixes a role that could not reach tools such as Google Docs (#18). A server is a local command or an http(s) URL under `[roles.<role>.mcp_servers.<name>]`, in the user-level config or a project's. It is written into the role's profile (`mcpServers` and an `@name` entry in `allowedTools`), and `ROSTER.md` shows it in a new `MCP servers` column. CAO starts Claude with `--strict-mcp-config`, so claude.ai connectors cannot be reached this way (use `caokit mcp use`). Every server warns that its tools cannot be limited, with more warnings for the General and for soft tools. A project change is logged in `DECISIONS.md`. `env` and headers are not supported, so no secret lands in a profile. Run `caokit install` again afterwards.
- Published on PyPI as `caokit`. `.github/workflows/release.yml` builds the package and uploads it through PyPI trusted publishing.
- CI (`.github/workflows/ci.yml`): ruff, mypy and the unit tests on macOS with Python 3.11 and 3.13.
- Versions are bumped with `bump-my-version` (configured in `pyproject.toml`), which updates both version strings and commits.
- Releases are automatic: merging a version bump to `main` uploads to PyPI, then creates the tag and the GitHub release from the top changelog section.
- Logo, badges and a reorganised README.

- Custom roles: `caokit role add|list|remove` defines roles beyond the four built-in ones. A custom role is a role file (`~/.config/caokit/roles/<name>.md`, or `.company/roles/<name>.md` for one project) plus a `[roles.<name>]` binding; it is rendered, validated and installed like the others, and `ROSTER.md` describes it to the General. Built-in roles cannot be replaced, `"*"` in `allowedTools` is refused, and a soft-enforcement tool is flagged.
- Example custom role `examples/roles/adversary.md`: an adversarial reviewer whose findings each carry a reproduction script.
- Per-role reasoning effort for Claude roles: an optional `effort` key (`low`, `medium`, `high`, `xhigh`, `max`) under `[roles.<role>]`, in the user-level config and in project overrides. On the command line, a binding takes an `@EFFORT` suffix (`--engineer claude:sonnet@high`, `--override engineer=:sonnet@high`, `--override general=@medium`, `role add NAME claude:opus@xhigh`). It is rendered as `claudeConfig: {"effort": ...}`, which CAO 2.5.4 passes to `claude --effort`, and `caokit role list` shows it. An effort on a tool without one (Antigravity, whose level is part of the model ID) is a roster error. A project that changes a role's tool drops the user-level effort, as it already drops the model.
- `caokit stop --worker ID` stops one worker and leaves the session up. A live test (2026-11-16) showed the General cannot do this itself while its handoff to that worker is running: `caokit send` is refused, a typed message waits about two minutes, and the General then has no terminal ID to delete. Afterwards the command leaves a message in the General's CAO inbox, which it reads when next idle (about 90 seconds later in the live run, once Claude Code moved the waiting handoff to the background).

### Changed
- `caokit launch` and `caokit restart` also accept merged tasks and archive finished task files, as `caokit tasks` does.
- `caokit launch` and `caokit restart` empty `.caokit/TEAM.md` when they start a new session, because the workers it lists are gone. The last one is kept as `.caokit/TEAM-previous.md`. The General now keeps one short row per existing worker and removes it when the worker is closed. Before, the file only grew. Run `caokit install` again.
- **Stopping an agent no longer deletes its work.** CAO force-deletes a worker's folder when the worker stops, with everything that is not committed. A `caokit stop` lost a worker's files this way on 2026-12-27. caokit now locks the folder: through a hook as soon as a Claude General assigns the worker, and in `caokit stop` and `caokit stop --worker` with any General. That hook also blocks `handoff` with `use_worktree`, whose folder CAO deletes by itself. `caokit reset` no longer calls `cao shutdown`, for the same reason. With a General on another tool, closing a worker or using `cao shutdown` directly still deletes its folder. Run `caokit install` again and restart running sessions.
- `caokit worktrees` lists folders and branches separately, with the number of unsaved files.
- Worker reports no longer land in the input box you type in. With a Claude General, an assigned worker writes its report to `.caokit/inbox/`, and a hook on the General hands it over while your draft stays as it was. Before, CAO pasted the report after your half-typed text and sent both. A Claude General now always starts as the Claude Code agent `caokit install` writes to `~/.claude/agents/`, which holds the hook. `caokit stop --worker` uses the same inbox. A General on another tool works as before. Run `caokit install` again and restart running sessions. An existing project keeps its old `COMMUNICATION_CONTRACT.md`; the new profiles override its callback rule, so nothing needs to change there.
- `caokit tasks` accepts a task whose work you merged, in worktree mode: it must be `REVIEW_READY` with a clean review of the merged commit, or a review the plan skipped. It records the merge in `DECISIONS.md`. The task file gains `Branch`, `Commit` and `Review` lines, which the General fills in after `caokit install` (#9).
- Each plan chooses its roles: the task file lists every role as included or skipped with a reason, and approving the plan approves them. Documentation-only work no longer needs the inspector. Changes to authentication, access rules, secrets, data deletion or CI are still always reviewed by it unless the human explicitly waives that. Access rules and CI are now plan-path triggers. Run `caokit install` again. An existing project keeps its old `REVIEW_CONTRACT.md` (which still requires review of every source change) and `TASK_TEMPLATE.md`: delete them and run `caokit init <repo>` to get the new ones, then re-apply your edits (#10).
- Telling the General you merged a task's work accepts the task; a separate "accept" is no longer needed. Run `caokit install` again. An existing project keeps its old `.caokit/contracts/STATE_CONTRACT.md`, because `init` never overwrites: delete it and run `caokit init <repo>` to get the new one, then re-apply your edits (#9).
- `caokit tasks` archives `ACCEPTED`, `CANCELLED` and `FAILED` tasks before it lists, so no manual `caokit tasks archive` is needed after a task finishes, and the General no longer asks for one. Run `caokit install` again to update the General's profile (#8).
- CI runs on Linux, so it no longer waits for a scarce macOS runner. caokit still supports only macOS.
- CI runs on every Python from 3.11 to 3.15, not only 3.11 and 3.13, and the package lists 3.14 and 3.15 as supported. `requires-python` stays `>=3.11` with no upper bound.
- Recommended Claude models swapped: `opus` for the General and `sonnet` for the engineer, matching the roster every live run used. The README example follows.
- Recommended Antigravity models: `gemini-helium-medium` for the scout, and `gemini-4-neon-high` for the inspector and a soft engineer. Google now offers the old ones (`gemini-3.8-flash-medium`, `gemini-4-argon-high`) on Enterprise plans only, so `agy models` no longer lists them on other plans. If your `~/.config/caokit/caokit.toml` or a project's `.caokit/caokit.toml` names an old one, change its `model` line and run `caokit install` again. Neon needs a paid plan; on a free or Plus plan use `gemini-helium-high` for the inspector.
- **The project folder is now `.caokit/`, not `.company/`**, following the convention of naming a tool's folder after the tool. In an existing project: `mv .company .caokit`, then `caokit init <repo>` (updates `.gitignore` and `ROSTER.md`) and `caokit install` again, because the role prompts name the folder. `caokit init` and the project commands say this when they find the old folder; nothing is moved for you.
- A role name that is not built in is no longer a config error by itself; it is a custom role and is rejected by the roster rules if it has no role file.

### Fixed
- A model that its tool does not list is reported with the recommended replacement, if your account lists that one. `caokit doctor` now warns about such models in an existing `caokit.toml`; before, nothing did.
- `caokit role remove --project` also removes the role's MCP servers from the project file. Left behind, they made the file invalid.
- `ROSTER.md` shows a role's reasoning effort in the Model cell (`sonnet@high`), so the General sees the same binding as `caokit role list` and the profiles (#4).
- `caokit install --project` rewrites `ROSTER.md` after a successful install, so a hand edit of `.caokit/caokit.toml` no longer leaves the roster out of date (#4).
- `caokit launch --headless` exits 1 and says how to answer when the General opens on a menu and the launch prompt is not delivered (`cao` reports this with exit code 0).
- `caokit send` prints the General's screen when it fails because the General is waiting on an interactive question.
- `caokit init --name` suggests `caokit server` and `caokit launch` as next steps, not a raw `cao launch`.

### Proven live (2026-11-15, on 0.3.0.dev0 from PyPI)
- `caokit reset --yes`; `tasks schedule --install` and `--remove` (crontab restored byte for byte).
- A custom role end to end (2026-11-16, on 0.3.0.dev2): given a path-handling task, the General put the `adversary` example role in its plan unprompted; the adversary wrote four reproduction scripts and reported a blocking symlink escape that the engineer's tests and the inspector had passed.
- Worktree mode with two parallel engineers, an engineer's mid-task question to the General, rework on the same terminal (second commit on the same branch), acceptance, a real merge with a conflict, `stop` and `tasks archive`.

### Removed
- `scripts/95-validate-e2e.sh`, a one-line wrapper from the numbered-script days. Run `python3 scripts/validate_e2e.py` directly; the README and TROUBLESHOOTING say so.
- `VERSION` (stale and unread) and `QUICKSTART.md` (a pointer to the README).

## v0.2.2 (2026-11-09)

### Added
- Per-task git worktrees through CAO's `use_worktree`: `caokit tasks policy --worktrees on|off`, `caokit worktrees` to list the `cao/*` branches, and a launch check that the repo is a git root with a commit. The General dispatches each engineer into its own worktree, keeps the terminal until acceptance, and sends rework to the same terminal; the engineer commits on its branch; the inspector reviews inside the checkout; the human merges. Reinstall profiles after turning it on.
- README note: git-ignored files (`node_modules`, `.venv`, `.env`) are absent from a worktree, so run the install step in it.

### Changed
- Worktree mode authorises `git show --stat HEAD` and `git branch --show-current` for the engineer; every engineer in the 4-way live test ran them and was flagged for it.

## v0.2.1 (2026-11-08)

### Fixed
- `status`, `send` and `stop` targeted `cao-cao-<name>` for projects whose session name starts with `cao-`; `stop` reported success while the session kept running.
- Session names carry a short hash of the project path (two checkouts called `app` no longer share a session).
- A launch or send message starting with `-` is no longer parsed as a `cao` option; an empty prompt file is an error.
- `reset` checks the roster and `uv` before moving anything, reports a hung or missing tool as an error naming the backup, installs CAO with a 15 minute timeout, refuses a symlinked or home-level CAO folder, and uses unique backup folders.
- `tasks schedule --install` no longer treats an unreadable crontab as empty, escapes `%` in paths, always uses an absolute `caokit` path, and saves `--keep-archived-days`.
- `tasks prune --days` below 1 is rejected; `uninstall` reports an unknown adapter as an error.

### Added
- `caokit launch --async`.

## v0.2.0 (2026-11-02): caokit replaces the bash kit

New Python CLI `caokit` (Python >= 3.11, no runtime dependencies, `uv tool install`), replacing hardcoded profile names with roles.

### Removed (replaced by `caokit`)
- Legacy profiles (`profiles/`, `generated-profiles/`), the Codex files (`codex/`), and the duplicated scaffold
  (`workspace/`, `contracts/`, `templates/`). The packaged scaffold in `src/caokit/data/scaffold` is the only copy.
- Scripts `00`, `05`, `10`, `20`, `30`, `40`, `50`, `60`, `70`, `80`, `90`, `96`, `97`. Use `caokit doctor`, `reset`,
  `install`, `init`, `server`, `launch`, `status`, `send` and `stop`. `95-validate-e2e.sh` and `token_usage.py` stay as dev tools.
- `validate_e2e.py` now runs entirely through `caokit` (project `e2e`, pinned roster).

### Added
- `caokit launch`, `status`, `send`, `stop`, `server`, `reset`, `uninstall`.
- `caokit doctor` also probes the CAO server and its web UI.
- `allow_soft_general` policy: `general` can be bound to a soft-enforcement tool such as Antigravity with `--allow-soft-general`.
- `caokit tasks policy|prune|schedule`: per-project retention for archived tasks and an opt-in cron entry.
- General role: update task state when a review returns; the cost estimate covers the General's own work; condensed command output is handled.
- `token_usage.py` labels a session by what it writes, not what it reads.

- `caokit doctor`: CLIs, auth, CAO version and single-install audit, roster check.
- `caokit company create`: writes `caokit.toml` (role -> tool + model). Models are validated against
  the tool (`agy models`); guardrails: cross-provider inspection (tool and model vendor), soft-enforcement
  engineer or General needs `--allow-soft-engineer` / `--allow-soft-general`, Codex is parked.
- `caokit install`: renders `<role>-<tool>` profiles, validates, installs, treats CAO's `Error:`-with-exit-0
  as failure, verifies the stored copy byte for byte, can move legacy profiles to a backup.
- `caokit init <repo>`: scaffolds `.company/`, writes `ROSTER.md` (with an unconfirmed suggested validation
  command), merges the project `.gitignore` (ignore `.company/*` except `contracts/`).
- Per-project setups: `caokit init <repo> --name <project> [--override role=tool:model]` writes
  `.company/caokit.toml` (git-ignored) and a namespaced `ROSTER.md`; `caokit install --project <repo>` installs
  `<project>_<role>-<tool>` profiles so projects never overwrite each other in CAO's global store.
  Measured on CAO 2.5.4: reinstalling the same name with another model silently replaces it, and a per-call
  model override is ignored for Antigravity profiles that pin a model, hence namespaced profiles.

## v0.1.0 — baseline (2026-11-01)

First published baseline of the CAO agent company kit. No behaviour changes from the validated state.

### Roster
- Claude Code + Antigravity (`agy`): `startup_captain`, `claude_engineer`, `claude_reviewer`,
  `agy_researcher` (`gemini-3.8-flash-medium`), `agy_reviewer` (`gemini-4-argon-high`).
- Codex dropped from the roster; profiles parked in `profiles/disabled-codex/`.
- Pinned to CAO **2.5.4** (installed with `uv tool`).

### Rules encoded in profiles, template and contracts
- Task intake: goal -> `PROPOSED` task file -> human approval -> `APPROVED`.
- Authorised validation commands, "Commands run" sections, independent reviewer re-run.
- Captain acceptance procedure (command-allowlist diff, contract-breach flagging). Not yet proven live.

### Validation evidence
- Claude + Antigravity roster: PASS, no nudge, ~6 min (`run-20261031-162009`).
- Earlier Codex-era runs failed for Codex-specific reasons (MCP approval deny, stale profile install);
  one passed after reset (`run-20261031-144118`).
- Interactive TASK-0002 in a separate repo worked end to end but exposed unauthorised `rm`
  commands and non-independent reviewer output, which led to the command-allowlist rules above.

### Known gotchas (documented in TROUBLESHOOTING.md)
- `cao install` prints `Error:` yet exits 0 on refusal; `REPLACE_LEGACY=1` handles it.
- macOS bash 3.2: no `case` inside `$( ... )`.
- Web UI only at `/`; do not type into the captain mid-turn; `--headless` without `--async` times out at 300s.

### Housekeeping
- `README.md` rewritten for the current roster (QUICKSTART folded in); `TROUBLESHOOTING.md` updated.
- Smoke-test task renamed `TASK-0001-two-provider-smoke-test.md`; scaffold/text references updated.

### Planned (not in this release)
- v1: General/engineer/scout/inspector roles decoupled from tools; `caokit` Python CLI.
