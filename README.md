<p align="center">
  <img src="https://raw.githubusercontent.com/ajzpiv97/cao-kit/main/docs/logo.svg" width="140" height="140" alt="caokit logo: a general's star above three double-chevron units"/>
</p>

<h1 align="center">caokit</h1>

<p align="center">
  <b>Command a swarm of coding agents from one terminal.</b>
</p>

<p align="center">
  <a href="https://github.com/ajzpiv97/cao-kit/actions/workflows/ci.yml"><img src="https://github.com/ajzpiv97/cao-kit/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"/></a>
  <a href="https://pypi.org/project/caokit/"><img src="https://img.shields.io/pypi/v/caokit?include_prereleases&color=blue" alt="PyPI"/></a>
  <a href="https://pepy.tech/project/caokit"><img src="https://img.shields.io/pepy/dt/caokit?color=blue&label=downloads" alt="Downloads"/></a>
  <a href="https://github.com/ajzpiv97/cao-kit/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue" alt="License: MIT"/></a>
  <a href="https://github.com/ajzpiv97/cao-kit/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+"/></a>
  <img src="https://img.shields.io/badge/Platform-macOS-lightgrey?logo=apple" alt="Platform: macOS"/>
  <a href="https://github.com/awslabs/cli-agent-orchestrator"><img src="https://img.shields.io/badge/CAO-2.5.4-FF9900" alt="CAO 2.5.4"/></a>
</p>

You talk to **one** commanding agent, the *General* (Claude Code by default). It drafts task files,
waits for your approval, then delegates to specialist coding-agent CLIs through
[CAO](https://github.com/awslabs/cli-agent-orchestrator) (`cli-agent-orchestrator`).

- **One agent to talk to.** The General takes the goal, writes the task file, dispatches an engineer,
  a scout and an inspector as the task needs, and reports back. You approve plans and accept results.
- **Review comes from a different vendor.** Claude implements and Antigravity inspects Claude's code,
  re-running the task's validation commands itself. caokit refuses a roster where author and reviewer
  share a provider unless you opt in.
- **Your subscriptions, your machine.** It drives the CLIs you already pay for, holds no credentials,
  and no agent may merge, push or deploy. The human commits.

**Get started.** Needs macOS, `tmux`, `uv`, CAO 2.5.4, `claude` and `agy` ([full install](#install)):

```bash
uv tool install --prerelease allow caokit   # 0.3.0 is in pre-release on PyPI
caokit doctor                  # checks CLIs, auth, CAO version and the server
caokit company create          # pick a tool and model per role
caokit install                 # install the profiles into CAO
caokit init /path/to/repo      # scaffold .caokit/ in your project
caokit server                  # terminal A: leave running
caokit launch /path/to/repo    # terminal B: talk to the General
```

The kit is generic: it assumes no particular project, language or stack. A project brings its
own validation commands (test/CI command) and its own rules.

- **Platform:** macOS (Apple Silicon tested), tmux backend.
- **CAO:** exactly **2.5.4**, installed with `uv tool`.
- **Status:** validated end to end with a Claude + Antigravity roster (see [Validation](#validation)).

**Contents:** [Install](#install) · [Quick start](#quick-start) · [Roles](#roles) ·
[Task workflow](#task-workflow) · [Working with the General](#working-with-the-general) ·
[Commands](#commands) · [Configuration](#configuration) · [Worktrees](#worktrees-one-per-task) ·
[Safety model](#safety-model) · [Validation](#validation) · [Developing caokit](#developing-caokit)

---

## Install

You need `git`, `tmux`, `uv`, `python3` (3.11+), CAO (`cao`, `cao-server`, `cao-mcp-server`),
`claude` and `agy`.

```bash
brew install tmux uv
uv tool install 'cli-agent-orchestrator==2.5.4'
curl -fsSL https://claude.ai/install.sh | bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
uv tool install --prerelease allow caokit                 # from PyPI; 0.3.0 is in pre-release
caokit doctor                                             # CLIs, auth, CAO version, single CAO install, server, roster
```

- Log in to `claude` and `agy` **directly, outside CAO**, once (send one harmless prompt each), so
  no login screen appears inside an orchestrated terminal. `agy models` lists the exact model IDs.
- Change the CAO version only with `uv tool install --force 'cli-agent-orchestrator==X'`, never
  `uv tool upgrade` or `cao update`.
- Other ways to install: the latest commit with `uv tool install git+https://github.com/ajzpiv97/cao-kit`, or
  from a checkout with `uv tool install --force --from . caokit` (repeat after pulling new changes).
- Upgrade with `uv tool upgrade --prerelease allow caokit`. Drop `--prerelease allow` once 0.3.0 is final.

## Quick start

```bash
caokit company create --general claude:opus --engineer claude:sonnet \
    --scout antigravity:gemini-helium-medium --inspector antigravity:gemini-4-neon-high
caokit install                         # render and install the profiles into CAO
caokit init /path/to/repo              # scaffold .caokit/, ROSTER.md, merge .gitignore
caokit server                          # terminal A: start cao-server (leave running)
caokit launch /path/to/repo            # terminal B: start the General in this project
```

`caokit company create` with no role flags asks for a tool and model per role and offers the
recommended one.

For a hands-off smoke test instead of talking to the General, launch the scaffolded TASK-0001:

```bash
caokit launch /path/to/repo --headless --auto-approve --prompt-file /path/to/repo/.caokit/prompts/first-run.md
caokit status /path/to/repo           # watch the workers
```

Expect artifacts under `.caokit/` (`artifacts/`, `research/`, `reviews/`, `decisions/`) and no
application-source changes.

## Roles

| Role | Default tool | Job | Tool limits |
|---|---|---|---|
| `general` | Claude Code, `permissionMode: auto` | Single entry point: task intake, dispatch, acceptance procedure, synthesis | Native: no Bash, Agent/Task, Monitor, or web ([can be added](#giving-a-role-web-access)). Read, list and write plus `cao-mcp-server` |
| `engineer` | Claude Code | Implements; runs **only** the task's authorised validation commands | Web blocked. `execute_bash` also unlocks Claude's Agent/Task tools, so "no subagents" is instruction-only |
| `scout` | Antigravity (`gemini-helium-medium`) | Research; does not build | Advisory only |
| `inspector` | Antigravity (`gemini-4-neon-high`) | Independent review; re-runs the authorised commands | Advisory only |

Why this split: **Claude implements, Antigravity inspects Claude's code.** Claude's tool limits are
enforced natively by CAO. Antigravity's are **advisory**: CAO launches it with
`--dangerously-skip-permissions`, so review must come from a different tool and model vendor than
the author.

Any role can be bound to any active tool (`caokit company create`). A soft-enforcement tool as
`engineer` or `general` needs an explicit opt-in (see [Policy](#policy)) because nothing then stops
it writing anywhere. Codex is parked (see [Parked: Codex](#parked-codex)).

### Custom roles

The four roles above are built in. Add your own when a job needs a different brief or different
limits, for example an adversarial reviewer, a migration planner or a cheap transcriber:

```bash
caokit role add auditor claude:haiku              # user level: writes ~/.config/caokit/roles/auditor.md
caokit role add auditor claude:haiku --project ~/proj-a   # this project only: .caokit/roles/auditor.md
caokit role add auditor claude --from my-role.md  # start from your own file instead of the template
caokit role list
caokit role remove auditor                        # unbinds it; the role file is kept
```

`role add` writes a starter role file, binds the role in `caokit.toml` and checks the roster. Then
edit the file, run `caokit install` and relaunch.

- **A custom role is a role file plus a binding.** The file has the same format as the built-in ones:
  CAO frontmatter (`description`, `role`, `allowedTools`, `mcpServers`) and the instructions. The
  binding is a `[roles.<name>]` table with `tool` and optional `model`, `effort` and [`tools`](#giving-a-role-web-access).
- **The General picks it by its description.** `ROSTER.md` lists each custom role with its
  `description`, so write that line as "when to use this role".
- **Limits come from the role file.** `allowedTools` is enforced natively on Claude and is advisory
  on Antigravity, which `role add` warns about. `"*"` is refused.
- **Built-in roles cannot be replaced.** A file named `general.md` or `engineer.md` is ignored, and
  a custom role never stands in for the inspector: a review a task includes or requires is still its job.
- **Names** are lowercase letters and digits. A project's role file wins over a user-level one with
  the same name, and a project can rebind a user-level role with `--override auditor=:sonnet`.
- A project's `.caokit/roles/` is git-ignored like the rest of `.caokit/` except `contracts/`.

A ready-made example is [`examples/roles/adversary.md`](https://github.com/ajzpiv97/cao-kit/blob/main/examples/roles/adversary.md):
an adversarial reviewer that attacks a change after the inspector approved it and backs every
finding with a reproduction script. Add it from a checkout with
`caokit role add adversary antigravity:gemini-4-neon-high --from examples/roles/adversary.md`.
In a live run on a path-handling task, the General chose it unprompted from its description, and it
reproduced a symlink escape that the engineer's tests and the inspector had both passed.

Keep `fs_write` in the General's profile. CAO's validator warns that it is "not recognised", but
that is a gap in its own vocabulary check, and removing it would block the General's `.caokit/`
writes.

### Giving a role web access

Only the scout can use the web by default. To let another role search and read pages, list `web_fetch`
under that role, in the user-level `caokit.toml` or a project's, then run `caokit install` again
(with `--project REPO` for a project) and start a new session:

```toml
[roles.general]
tools = ["web_fetch"]
```

- For Claude, `web_fetch` unblocks both WebSearch and WebFetch.
- It is the only tool this setting accepts. Shell or write access would undo the limits a role is built on.
- A project's list replaces the user-level one, so `tools = []` takes web access away in that project.
- `caokit install` warns about it, and `ROSTER.md` gains an `Extra tools` column. A web page may try to give
  the role instructions, and its searches leave your machine. Larger research still belongs to the scout.

### Giving a role an MCP server

Every profile declares one MCP server, `cao-mcp-server`, which is how a role reports back. CAO launches
Claude with `--strict-mcp-config`, so a role sees **only** the servers its profile declares. There are two
ways to give a role more.

**A server you already have in Claude Code** (Claude roles only), including connectors of your claude.ai
account such as Google Drive. You pick each one by the name `claude mcp list` shows; the rest stay out of
reach, and so does anything you connect later:

```bash
caokit mcp use general "claude.ai Google Drive" --project ~/proj-a                 # every tool it has
caokit mcp use general "claude.ai Google Drive" --only search_files,read_file_content --project ~/proj-a
caokit mcp remove general "claude.ai Google Drive" --project ~/proj-a
caokit install --project ~/proj-a                                                  # then start a new session
```

```toml
[roles.general]
claude_servers = ["claude.ai Google Drive/search_files", "claude.ai Google Drive/read_file_content"]
```

- The role uses your sign-in, so it acts as you. Prefer `--only` with the tools it needs: Drive's full set
  can share and trash files.
- `use` replaces what the role had of that server. A project's `claude_servers` list replaces the user-level one.
- To make this work, `caokit install` also writes `~/.claude/agents/<profile>.md`, and CAO starts the role as
  that Claude Code agent. Its instructions then replace Claude Code's standard prompt instead of adding to
  it. The role's model and effort come from that file, so `caokit status` shows `Honored: no`.
- The role cannot call the tools of servers you did not pick, but their names and usage notes may still
  appear in its context.

**A server only this role should have**, declared in `caokit.toml`:

```bash
caokit mcp add engineer docs --url https://mcp.example.com/mcp          # user level
caokit mcp add scout notes --project ~/proj-a -- npx -y some-notes-server   # this project; local process after `--`
caokit mcp list [--project ~/proj-a]
caokit mcp remove scout notes --project ~/proj-a
caokit install [--project ~/proj-a]                                     # renders the profile again
```

```toml
[roles.engineer.mcp_servers.docs]
url = "https://mcp.example.com/mcp"

[roles.scout.mcp_servers.notes]
command = "npx"
args = ["-y", "some-notes-server"]
```

- A project's servers are added to the user-level ones, and a project server replaces a user-level one of
  the same name. `ROSTER.md` gains an `MCP servers` column once any role has one.
- A role can call **every** tool a server exposes, because CAO's tool limits cover only its own tools. So
  `caokit mcp add` warns, and warns more for the General (it should coordinate, not edit) and for a soft
  tool such as Antigravity, which registers the server in its own machine-wide config.
- `env` and headers are not supported, so no secret is written into a plain-text profile. Use a server that
  takes its credentials from its own login.
- A change made with `--project` is logged in `.caokit/DECISIONS.md`, since it widens what a role can reach.

## Task workflow

1. **Intake.** You state the goal. The General writes `.caokit/tasks/TASK-NNNN-<slug>.md` from the
   template, chooses its roles (below), then takes one of two paths:
   - **Fast path**, for a clear task that needs at most two agents and meets no plan-path trigger:
     the General records `APPROVED` under the pre-authorised rule and dispatches without stopping.
     You review the output afterwards.
   - **Plan path**, for anything else: `State: PROPOSED`, a Team plan with a per-agent cost
     estimate, draft acceptance checks marked "human must confirm", then the General **stops** for
     your approval. Triggers are auth, access rules, secrets or CI, data deletion or migration, new
     dependencies, anything external, ambiguity, skipping a default role, or more than two agents. In
     Claude Code's plan mode approval is always forced.

   The task file lists every role as included or skipped, with why. By default, documentation needs
   the engineer only, code adds the inspector, access rules also add an adversary if you have one,
   and research is the scout plus the inspector. Approving the plan approves the roles. A change to
   authentication, access rules, secrets, data deletion or CI is always reviewed by the inspector
   unless you explicitly waive it, and the waiver goes in `DECISIONS.md`.
2. **Approval.** Only your explicit approval moves a plan-path task to `APPROVED`, logged in
   `DECISIONS.md`. You own the acceptance checks and the allowed-path review.
3. **Clarification.** Workers ask the General (see [Worker reports](#worker-reports)); the General answers from the task
   file and repository if it can, and otherwise asks you. It does not guess.
4. **Authorised validation commands.** The engineer and inspector run exactly the commands the task
   lists and nothing else (no `rm`/cleanup, installs, network, or state-changing git). Both write a
   **Commands run** section with real output. The inspector re-runs the commands itself.
5. **Acceptance procedure.** The General diffs every reported command against the allowlist and flags
   extras as a **contract breach**. It never accepts silently.
6. **Accept.** Only you move a task to `ACCEPTED`: say "accept", or merge the work and tell the
   General you merged. In [worktree mode](#worktrees-one-per-task), `caokit launch` and `caokit tasks` also
   see the merge themselves. Checks that had not passed are recorded as waived, and a task with a serious finding or a
   required review still open is never accepted without asking you. There is nothing
   to tidy up: the next `caokit launch` or `caokit tasks` archives the finished task file.

Task files are the audit trail. Contracts live in `.caokit/contracts/` and are tracked by git; the
rest of `.caokit/` is git-ignored.

## Working with the General

- `caokit launch` **without** `--headless` attaches you to the General's Claude Code inside tmux.
  Workers are other tmux windows: `Ctrl-b w` lists them, `Ctrl-b d` detaches (the session keeps running).
- Web UI with live terminals: `http://127.0.0.1:9889/` (root path only). `cao tui` also exists.
- Type to the General whenever you like, in its own terminal. With a Claude General, worker reports do
  not go through your input box (see [Worker reports](#worker-reports)).
- `caokit send "<msg>"` messages the General from another terminal. CAO pastes that message into the
  General's input box, so don't use it while you have a draft there.
- Session names get a `cao-` prefix (project `proja` becomes `cao-proja`).
- Never use `cao launch --yolo` and never `allowedTools: ["*"]`: both bypass restrictions.

### Worker reports

CAO delivers a message by pasting it into a terminal and pressing Enter. In the General's terminal that
would also send whatever you had half typed. So with a Claude General, an assigned worker writes its
report or question to `.caokit/inbox/`. A Claude Code hook on the General notices the file within
seconds and hands it over, and your draft stays as it was. Delivered reports are kept in
`.caokit/inbox/read/`.

The hook is in `~/.claude/agents/<general profile>.md`, which `caokit install` writes, so it runs for the
General only and your own Claude Code settings are not changed. The General always starts as that agent;
its `tools` list still limits what it can call.

Claude Code is the only tool that can be woken this way. With a General on another tool, workers use
CAO's `send_message`, which pastes: don't leave a draft in that terminal.

### Desktop pet

`caokit launch /path/to/repo --pet` starts the General and puts a small general on your desktop. For a
session that already runs, use `caokit pet /path/to/repo`. The pet stays when you close the terminal.

- It opens a bubble and makes a sound when the General has a question, is done or something failed. It
  stays quiet while agents work.
- Type in the bubble to talk to the General; the answer appears there in full. It sends nothing when the
  General is busy, waits in a menu, or has a draft in its input box, and gives you your text back.
- "Open terminal" goes to the terminal that already shows the session, at the agent the bubble is about.
  In Terminal and iTerm2 it picks the tab; macOS asks once whether to allow that. In other apps you pick
  the tab yourself.
- Click the pet to open or close the bubble and drag it to move it. Drag an upper corner of the bubble to
  stretch it. Right-click for other looks, your own drawings, mute and quit.
- For your own drawings, choose "Open my art folder" and put in `pet.png`, or one for each mood:
  `working.png`, `question.png`, `done.png`, `problem.png` and `asleep.png`. Then choose "Reload my art".

The window is a small Swift program that caokit builds on your Mac at the first start, so it needs Apple's
command line tools (`xcode-select --install`). It talks only to the CAO server on your machine. The empty
input box is recognised in Claude Code only, so with a General on another tool the pet shows its state but
does not send.

## Commands

Destructive commands (`uninstall`, `tasks prune`, `reset`) are dry runs unless you pass `--yes`.

**Setup**

| Command | Purpose |
|---|---|
| `caokit doctor` | Check CLIs, auth, CAO version, a single CAO install (uv tool only), the server and its web UI, and the roster |
| `caokit company create [--general\|--engineer\|--scout\|--inspector TOOL[:MODEL][@EFFORT]] [--force]` | Write `caokit.toml` (role to tool and model), with every guardrail checked; `--force` overwrites an existing file |
| `caokit install [--project REPO]` | Render, validate, install and byte-verify profiles; `--replace-legacy` / `--remove-legacy` for old copies |
| `caokit uninstall [--project REPO] [--yes]` | Remove a roster's profiles from CAO. Leftover `agent-context` copies are moved to a backup, not deleted |
| `caokit init REPO [--name P] [--override ROLE=TOOL[:MODEL][@EFFORT]] [--force-project]` | Scaffold `.caokit/` in a git repo; `--name` namespaces its profiles; `--force-project` overwrites an existing project file |
| `caokit role list\|add\|remove [NAME] [TOOL[:MODEL][@EFFORT]] [--project REPO] [--from FILE]` | Manage [custom roles](#custom-roles) beyond the four built-in ones |
| `caokit mcp list\|add\|use\|remove [ROLE] [NAME] [--url URL \| -- CMD ARG...] [--only TOOL,...] [--project REPO]` | Give a role extra [MCP servers](#giving-a-role-an-mcp-server) |
| `caokit reset [--yes]` | Back up CAO's state, reinstall CAO 2.5.4 and the profiles |

**Running a session**

| Command | Purpose |
|---|---|
| `caokit server` | Run `cao-server` (tmux backend) in the foreground |
| `caokit launch [REPO]` | Start the project's General; `--prompt-file F`, `--headless`, `--auto-approve`, `--async`, `--pet` (also show the [desktop pet](#desktop-pet)). A new session starts with an empty `TEAM.md`; the last one is kept as `TEAM-previous.md`. Also does what `caokit tasks` does, without the listing |
| `caokit status [REPO]` | Show sessions and workers |
| `caokit pet [REPO] [--demo]` | Put a small general on your desktop that calls you when the General needs you ([desktop pet](#desktop-pet)). `--demo` shows its moods and sends nothing |
| `caokit send MESSAGE [--repo REPO] [--timeout S]` | Message the General (waits up to 600 s by default) |
| `caokit stop [REPO] [--dry-run]` | Stop every agent of the session. Worker folders stay as they are, uncommitted files included |
| `caokit stop [REPO] --worker ID` | Stop one worker (ID from `caokit status`); the session and the General stay up, and the General is told. The worker's folder stays |
| `caokit restart [REPO] [--dry-run]` | `caokit stop`, then `caokit launch` with the same options. Deletes nothing |

**Tasks and worktrees**

| Command | Purpose |
|---|---|
| `caokit tasks [list] [REPO]` | Open tasks and what blocks them (`--all` includes finished ones). Also accepts merged tasks, archives finished task files and writes `.caokit/TASKS.md` |
| `caokit tasks archive [REPO] [--delete]` | Move `ACCEPTED`, `CANCELLED` and `FAILED` tasks to `.caokit/tasks/archive/`; `--delete` removes them instead |
| `caokit tasks policy [REPO] [--keep-archived-days N] [--worktrees on\|off]` | Set how long a project keeps archived tasks, and whether each task gets its own worktree |
| `caokit tasks prune [REPO] [--days N] [--yes]` | Delete archived tasks older than the policy |
| `caokit tasks schedule [REPO] [--install\|--remove] [--at HH:MM]` | Print, add or remove the daily cron entry that archives and prunes |
| `caokit worktrees [REPO]` | List the workers' folders and `cao/*` branches, with unsaved files and unmerged commits |
| `caokit cleanup [REPO] [--dry-run\|--yes] [--only ID [--discard]]` | Delete the [folders and branches of finished workers](#cleaning-up) |

## Configuration

Config lives in `~/.config/caokit/caokit.toml` (`$CAOKIT_HOME` or `--config` to override). Roles are
tool-agnostic; concrete CAO profiles are named `<role>-<tool>` (CAO allows only `[A-Za-z0-9_-]`).

### Per-project setups

CAO's profile store is machine-global (profiles are not looked up in a project directory), so two
projects sharing `engineer-claude` would overwrite each other's model. Give a project its own
namespaced profiles:

```bash
caokit init ~/proj-a --name proja                          # same roster as the user-level config
caokit init ~/proj-b --name projb --override engineer=:sonnet --override scout=claude:haiku
caokit install --project ~/proj-a                          # installs proja_general-claude, proja_engineer-claude, ...
caokit install --project ~/proj-b
caokit launch ~/proj-a                                     # session cao-proja
```

- Two layers: the user-level `caokit.toml`, then the project's `.caokit/caokit.toml` (git-ignored) with a
  `[project] name`, optional `[policy]`, `[tasks]`, and per-role `tool`/`model`/`effort`/`tools` overrides.
- Override forms: `role=tool`, `role=tool:model`, `role=:model` (keep the tool), each with an optional
  `@effort`, and `role=@effort` (keep the tool and model). Changing a role's tool drops the
  user-level model and effort unless you give them again (they mean nothing to another tool).
- Names are `<project>_<role>-<tool>`; the project is 1-24 lowercase letters, digits or `-`.
- All guardrails (cross-provider inspection, soft-tool opt-ins, model validation) re-run on the merged config.
- After editing `.caokit/caokit.toml` by hand, run `caokit install --project REPO`: it reinstalls the
  profiles and rewrites `ROSTER.md`. `caokit init REPO` (no `--name`) rewrites `ROSTER.md` alone.
- Without `--name`, `init` uses shared `<role>-<tool>` profiles, and the session is named after the directory.
- Each project is its own CAO session; one `cao-server` serves them all.
- Remove a project's profiles with `caokit uninstall --project ~/proj-a --yes` (it touches only that project's names).

### Reasoning effort

A Claude role can set its own reasoning effort: `low`, `medium`, `high`, `xhigh` or `max`. Without
one, the role uses `effortLevel` from `~/.claude/settings.json`, which applies to every Claude Code
session on the machine.

```toml
[roles.general]
tool = "claude"
model = "opus"
effort = "medium"

[roles.engineer]
tool = "claude"
model = "sonnet"
effort = "high"
```

- On the command line, add `@EFFORT` to a binding: `--engineer claude:sonnet@high`,
  `--override engineer=:sonnet@high`, `--override general=@medium` (effort only), or
  `caokit role add auditor claude:opus@xhigh`.
- The profile gets `claudeConfig: {"effort": "high"}`, and CAO starts Claude Code with
  `--effort high`. Reinstall (`caokit install`, or `--project REPO`) after a change.
- `caokit role list` shows it as `claude:sonnet@high`, and `ROSTER.md` as `sonnet@high`.
- An `effort` on an Antigravity role is rejected. `agy` 1.5.25 has an `--effort` flag, but CAO
  2.5.4 never passes it, so choose the level through the model ID instead (for example
  `gemini-4-neon-high`).

### Policy

| Setting | Where | Effect |
|---|---|---|
| `allow_soft_engineer` | `[policy]` / `--allow-soft-engineer` | Lets a soft-enforcement tool (Antigravity) be the engineer |
| `allow_soft_general` | `[policy]` / `--allow-soft-general` | Lets a soft-enforcement tool be the General. CAO cannot deny its tools, so it could write anywhere and run commands. Prompt rules are all that hold it back |
| `allow_single_provider` | `[policy]` / `--allow-single-provider` | Downgrades the cross-provider inspection rule to a warning |
| `keep_archived_days` | project `[tasks]` | `tasks prune` deletes archived tasks older than this; unset keeps them forever |

### Keeping and pruning finished tasks

`.caokit/TASKS.md` lists the open tasks. caokit writes it from the task files, so nobody has to keep it up to date: at every
`caokit launch`, `caokit restart` and `caokit tasks`, and through a hook each time a Claude General saves a file. A task
file without a valid state is named under "Problems" instead of being left out. `BACKLOG.md` is for the General's notes.

`caokit launch` and `caokit tasks` move finished tasks out of the active folder and stamp the
archive date (`caokit tasks archive` does only that, without a listing).
Archived tasks are kept until the project's policy says otherwise:

```bash
caokit tasks policy ~/proj-a --keep-archived-days 90     # per project, stored in .caokit/caokit.toml
caokit tasks prune ~/proj-a                              # dry run: lists archived tasks older than 90 days
caokit tasks prune ~/proj-a --yes                        # deletes them
caokit tasks schedule ~/proj-a                           # prints the daily cron line
caokit tasks schedule ~/proj-a --install --at 03:17      # adds it to your crontab (only its own line)
```

Scheduling uses cron. `--install` refuses until a retention policy exists, replaces only the line
for that project, and `--remove` takes it out again. cron runs with a minimal environment, so the line
uses the absolute path to `caokit`. On macOS cron may need Full Disk Access to read your project folder.

## Worktrees: one per task

```bash
caokit tasks policy /path/to/repo --worktrees on   # needs a git repo root with a commit
caokit install                                     # reinstall profiles so the roles carry the rules
caokit worktrees /path/to/repo                     # list the workers' folders and branches
caokit cleanup --dry-run /path/to/repo             # show which of them are finished
```

With it on, the General dispatches each source-changing engineer through CAO's `use_worktree`: a private checkout at
`<repo>/.cao/worktrees/<terminal-id>` on branch `cao/<terminal-id>`, cut from HEAD. What to know:

- The engineer **commits on its own branch** (the only git write any worker may do, and only there).
- **Stopping an agent stops only the agent.** By itself, CAO force-deletes a worker's folder with everything uncommitted
  in it. With a Claude General, caokit locks the folder (`git worktree lock`) as soon as the worker is assigned, so it
  stays whoever closes the worker. `caokit stop` and `caokit restart` lock every folder first, with any General. The next `caokit launch` lists folders with unsaved work and tells the General.
- **Not covered:** with a General on another tool than Claude, the folder is still deleted when an agent closes
  the worker, or on `cao shutdown`.
- The General keeps the engineer's terminal until the task is accepted or cancelled, and sends rework to the same
  terminal, so one task is one worktree.
- The inspector reviews and re-runs the validation commands inside that checkout (`cd <worktree> && ...`).
- **You merge**: `git merge cao/<id>`. The next `caokit tasks` accepts the task, or tell the General you merged. caokit
  never merges, and deletes a branch only in `caokit cleanup`.
- **What `caokit tasks` accepts:** a `REVIEW_READY` task whose recorded commit was reviewed clean (or whose plan
  skipped review) and is either in your default branch or was the head of a merged pull request from its `cao/<id>`
  branch. Squash and rebase merges are only seen through the pull request, which needs `gh` signed in and an
  `origin` on GitHub. Any other merged task is reported and left for the General.
- A new worktree starts from the last commit, so uncommitted changes in your main checkout are not in it.
- `.caokit/` is git-ignored, so agents read and write it at the project root, not in the checkout.
- **Git-ignored files are not in the checkout** (`node_modules`, `.venv`, `.env`, build caches). Have the task's authorised commands start with your install step (`npm ci`, `pnpm install --frozen-lockfile`,
  `uv sync`); pnpm and uv share a global store, so that is cheap. Do not symlink the main `node_modules` in: parallel
  engineers would write into one shared tree. CAO has no setup hook, so caokit does not run the install for you yet.

### Cleaning up

Kept folders add up, so run `caokit cleanup` now and then. It lists what it would delete and asks first; `--dry-run`
only lists, `--yes` does not ask.

| Leftover | What happens |
|---|---|
| Folder with everything committed | Deleted, with its git-ignored files such as `node_modules` |
| Branch merged into your current branch | Deleted |
| Folder with unsaved files or a `.env*` file | Kept, unless you name it: `caokit cleanup --only ID --discard` |
| Folder git cannot read | Kept, unless you name it the same way |
| Folder with another worktree inside it | Always kept, until the inner one is gone |
| Branch with unmerged commits | Always kept. A squash-merged branch looks unmerged to git, so delete it yourself. All are kept while no branch is checked out |
| Anything of a running worker, or a folder you locked | Always kept |

## Safety model

- Claude roles: CAO deny-lists (native) plus `permissionMode: auto`.
- Antigravity: restrictions are **advisory**; treat its profile as guidance, not a boundary.
- No path-level enforcement: any agent with write access can write anywhere in the repo. Turn on
  [worktrees](#worktrees-one-per-task) so each writing task gets its own git worktree, and inspect
  `git diff` afterwards.
- No role may deploy, merge, push, contact third parties, use production credentials, change billing,
  or run destructive git. The human commits.
- Human approval is required for plan-path tasks, acceptance, merges, pushes, deployments, secrets,
  dependency changes and destructive actions.
- The kit holds no credentials by design.

## Validation

Last run on the `caokit` path: PASS with 13 checks passing and 1 manual (read the synthesis). About
122k fresh Claude tokens (input, output and cache writes), plus about 1.0M cache reads. Antigravity
leaves no token data, so its share is not counted.

The proof harness is `scripts/validate_e2e.py`, run from a checkout of this repo:

```bash
python3 scripts/validate_e2e.py                       # exit code 0 on PASS, 1 otherwise
TIMEOUT_MIN=30 KEEP_SESSION=1 python3 scripts/validate_e2e.py
```

It builds a throwaway repo (`taskly` sample app) under `validation/`, runs `caokit init --name e2e` and
`caokit install --project`, launches TASK-0001 with `caokit launch`, polls the CAO API, collects evidence and
writes `evidence/ACCEPTANCE.md` with a PASS/FAIL verdict and `evidence/token-usage.md`. Knobs, with their defaults:
`TIMEOUT_MIN=60 POLL_SEC=15 AUTO_NUDGE=1 STALL_MIN=10 KEEP_SESSION=0 FORCE_REPLACE=0 SKIP_AGY_MODELS=0`.
It needs Python 3.11+ and the tools in [Install](#install). It runs real Claude and Antigravity sessions, so it
uses your subscriptions. `validation/` is local run evidence and is not committed.

## Developing caokit

```bash
export PYTHONPATH=src
uvx ruff check src tests && uvx ruff format --check src tests   # lint + format (Google docstrings enforced)
uvx mypy                                                          # strict types for src, lenient for tests
python3 -B -m unittest discover -s tests -t .                    # unit tests (a real-cao test runs if `cao` is installed)
```

CI (`.github/workflows/ci.yml`) runs the same four checks on Linux for every push to `main` and every
pull request, because GitHub's macOS runners are scarce. It is one job: the unit tests run on every Python
from 3.11 to 3.15, one after another. caokit supports only macOS, so run the tests on a Mac before you merge.

Ruff and mypy both target Python 3.11, the minimum (`requires-python = ">=3.11"`); caokit has no
runtime dependencies. `uv tool install` fetches a suitable interpreter, so the system Python does
not matter.

### Branches and pull requests

`main` is always releasable. Work happens on a short-lived branch and reaches `main` through a
pull request that CI has passed, merged as one squashed commit:

```bash
git switch -c stop-worker              # a short name for the change
git push -u origin stop-worker
gh pr create --fill
gh pr merge --squash --delete-branch   # once CI is green
```

### Releasing

A release is a version bump merged to `main`. Versions follow PEP 440 and are bumped with
[`bump-my-version`](https://github.com/callowayproject/bump-my-version), which rewrites the version
in `pyproject.toml` and `src/caokit/__init__.py` and commits. Update `CHANGELOG.md` first, then:

```bash
git switch -c release
uvx bump-my-version show-bump          # preview what each bump would produce
uvx bump-my-version bump pre_n         # 0.3.0.dev0 -> 0.3.0.dev1
uvx bump-my-version bump pre_l         # 0.3.0.dev1 -> 0.3.0.rc0, and again -> 0.3.0
uvx bump-my-version bump minor         # 0.3.0 -> 0.4.0.dev0   (start a new version)
git push -u origin release && gh pr create --fill
```

Merging that pull request runs `.github/workflows/release.yml`. It sees a version with no tag,
builds, uploads to PyPI, then creates the `vX.Y.Z` tag and the GitHub release, with the top section
of `CHANGELOG.md` as the notes (marked pre-release for `dev` and `rc` versions). Nothing is tagged
if the upload fails; rerun the workflow from the Actions tab to retry.

`scripts/validate_e2e.py` (the harness above) and `scripts/token_usage.py` (Claude token use per
session) are development tools for this repo, not part of the installed CLI.

## Parked: Codex

Codex was removed after every CAO failure turned out to be Codex-specific (MCP approval denied,
inherited `xhigh` reasoning, config drift). Its adapter is kept as metadata only and cannot be
selected. If Codex returns, the `send_message` callback needs:

```yaml
codexConfig:
  mcp_servers.cao-mcp-server.tools.send_message.approval_mode: "approve"
```

and an explicit `model_reasoning_effort`. Codex 0.134+ reads `~/.codex/NAME.config.toml` files.
The old Codex profile files are in git history.

## More

[`TROUBLESHOOTING.md`](https://github.com/ajzpiv97/cao-kit/blob/main/TROUBLESHOOTING.md), [`SOURCES.md`](https://github.com/ajzpiv97/cao-kit/blob/main/SOURCES.md), [`CHANGELOG.md`](https://github.com/ajzpiv97/cao-kit/blob/main/CHANGELOG.md).

## License

MIT, see [`LICENSE`](https://github.com/ajzpiv97/cao-kit/blob/main/LICENSE).
