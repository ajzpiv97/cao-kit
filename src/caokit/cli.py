"""caokit command line."""

import argparse
import functools
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import __version__, cleanup, schedule, worktrees
from .adapters import ROLES, AdapterError, adapter_ids, default_runner, load_adapter
from .claude_agent import agents_dir, watches_inbox
from .cleanup import count, losses
from .company import CompanyError, create_company, parse_binding, write_company
from .config import (
    Binding,
    ConfigError,
    default_path,
    load_config,
    parse_claude_servers,
    parse_mcp_servers,
)
from .doctor import format_report, run_doctor
from .inbox import INBOX, post
from .init_project import InitError, init_project, reset_team, write_roster
from .install import (
    InstallError,
    cao_home,
    find_legacy,
    install_profiles,
    remove_legacy,
    uninstall_profiles,
)
from .launch import (
    api_base,
    build_launch_argv,
    build_send_argv,
    build_status_argv,
    build_stop_argv,
    session_id,
    session_name,
)
from .mcp_servers import (
    McpError,
    add_server,
    describe,
    list_claude_servers,
    list_servers,
    remove_server,
    set_claude_server,
)
from .merges import accept_merged
from .pet import PetError
from .pet import start as start_pet
from .project import (
    check_effective,
    effective_config,
    load_overrides,
    resolve_project,
    set_keep_archived_days,
    set_worktrees,
    worktrees_enabled,
)
from .render import profile_name
from .reset import ResetError, plan, run_reset
from .roles import RoleError, add_role, list_roles, remove_role
from .roster import check_roster
from .sessions import is_running
from .tasklist import write_list
from .tasks import (
    TaskError,
    archive_finished,
    format_tasks,
    load_tasks,
    prune_archive,
    with_blockers,
)


def _ask(prompt: str, default: str) -> str:
    """Prompt on stdin, returning ``default`` when the answer is blank.

    Args:
        prompt: Question text.
        default: Value shown in brackets and used for an empty answer.

    Returns:
        The stripped answer or the default.
    """
    ans = input(f"{prompt} [{default}]: ").strip()
    return ans or default


def _interactive_bindings() -> dict[str, Binding]:
    """Ask for a tool and model per role, offering the adapter's recommendation.

    Returns:
        One :class:`Binding` per role. A model answer of ``none`` means "use the
        tool's own default" and is stored as None.
    """
    print("Pick a tool and model per role. Enter accepts the recommendation.")
    active = ", ".join(t for t in adapter_ids() if load_adapter(t).status == "active")
    print(f"Tools: {active} (codex is parked)")
    out: dict[str, Binding] = {}
    for role in ROLES:
        # Claude does the building roles; Antigravity gives the independent second opinion.
        default_tool = "claude" if role in ("general", "engineer") else "antigravity"
        tool = _ask(f"{role} tool", default_tool)
        try:
            rec = load_adapter(tool).cap(role).recommended_model or "none"
        except AdapterError:
            rec = "none"  # unknown tool: roster validation will report it with a clear error
        model = _ask(f"{role} model (or 'none' for the tool default)", rec)
        out[role] = Binding(tool, None if model == "none" else model)
    return out


def cmd_doctor(a: argparse.Namespace) -> int:
    """Run ``caokit doctor``.

    Args:
        a: Parsed arguments (uses ``config``).

    Returns:
        1 if any check failed, else 0.
    """
    rep = run_doctor(a.config)
    print(format_report(rep))
    return 1 if rep.failed else 0


def cmd_company_create(a: argparse.Namespace) -> int:
    """Run ``caokit company create``.

    Args:
        a: Parsed arguments (role specs, policy flags, ``force``, ``config``).

    Returns:
        0 on success, 1 if the roster is invalid or the file cannot be written,
        2 if no roles were given and stdin is not a terminal.
    """
    bindings: dict[str, Binding] = {}
    for role in ROLES:
        spec = getattr(a, role)
        if spec:
            bindings[role] = parse_binding(spec)
    if not bindings:
        if not sys.stdin.isatty():
            # Never block on input() in a pipe or CI job.
            print(
                "error: pass --general/--engineer/--scout/--inspector (tool[:model]) "
                "or run interactively",
                file=sys.stderr,
            )
            return 2
        bindings = _interactive_bindings()
    try:
        cfg = create_company(
            bindings,
            a.allow_soft_engineer,
            a.allow_single_provider,
            allow_soft_general=a.allow_soft_general,
        )
        path = write_company(cfg, a.config, a.force)
    except CompanyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Wrote {path}\nNext: caokit install")
    return 0


def cmd_install(a: argparse.Namespace) -> int:
    """Run ``caokit install``.

    Args:
        a: Parsed arguments (``config``, ``project``, ``replace_legacy``,
            ``remove_legacy``).

    Returns:
        0 on success, 1 on a config/roster error or if any profile failed to install.
        In project mode, ``.caokit/ROSTER.md`` is rewritten after a successful install.
    """
    try:
        cfg = load_config(a.config)
        if a.project:
            # Project mode: the user-level config plus the project's overrides, installed
            # under <project>_<role>-<tool> names so other projects are not affected.
            cfg = effective_config(Path(a.project), cfg)
        home = cao_home()
        legacy = [] if a.project else find_legacy(home)  # legacy cleanup is machine-wide only
        res = install_profiles(cfg, home, replace_legacy=a.replace_legacy)
        # The roster describes the same bindings, so keep it in step with the profiles.
        roster = write_roster(Path(a.project), cfg) if a.project and not res.failed else None
    except (ConfigError, InstallError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if res.failed:
        print(f"FAILED: {', '.join(res.failed)}", file=sys.stderr)
        print(
            'If the error mentions "without CAO source provenance", rerun with --replace-legacy.',
            file=sys.stderr,
        )
        return 1
    if roster:
        print(f"Updated {roster}")
        print("A running session keeps its old profiles: `caokit stop`, then `caokit launch`.")
    if legacy:
        print(f"Legacy profiles still installed: {', '.join(legacy)}")
        do = a.remove_legacy
        # Only ask interactively; in a pipe, never move files without the explicit flag.
        if not do and sys.stdin.isatty():
            do = input(f"Move them to a backup folder under {home}? [y/N] ").strip().lower() == "y"
        if do:
            print(f"Moved to {remove_legacy(home, legacy)}")
        else:
            print("Left in place. Run `caokit install --remove-legacy` to move them to a backup.")
    return 0


def cmd_uninstall(a: argparse.Namespace) -> int:
    """Run ``caokit uninstall [--project REPO] [--yes]``: remove the roster's CAO profiles.

    Args:
        a: Parsed arguments (``config``, ``project``, ``yes``).

    Returns:
        0 on success or on a dry run, 1 if the config is invalid or a removal failed.
    """
    try:
        cfg = load_config(a.config)
        if a.project:
            cfg = effective_config(Path(a.project), cfg)
        res = uninstall_profiles(cfg, apply=a.yes)
    except (ConfigError, InstallError, AdapterError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    verb = "Removed" if a.yes else "Would remove"
    print(f"{verb}: {', '.join(res.removed) or 'nothing'}")
    if res.missing:
        print(f"Not installed: {', '.join(res.missing)}")
    if res.backup:
        print(f"Leftover agent-context copies moved to {res.backup}")
    if res.failed:
        print(f"FAILED: {', '.join(res.failed)}", file=sys.stderr)
        return 1
    if res.removed and not a.yes:
        print("Dry run only. Rerun with --yes to remove them.")
    return 0


def cmd_init(a: argparse.Namespace) -> int:
    """Run ``caokit init <repo>``.

    Args:
        a: Parsed arguments (``repo``, ``config``, ``name``, ``override``,
            ``force_project``).

    Returns:
        0 on success, 1 if the config or overrides are bad, or the target is not a git
        repo.
    """
    try:
        base = load_config(a.config)
        repo = Path(a.repo)
        cfg, new_overrides = resolve_project(repo, base, a.name, a.override)
        if cfg.project:
            errors, warnings = check_effective(cfg, new_overrides)
            for w in warnings:
                print("WARNING: " + w)
            if errors:
                print("error: " + "\n       ".join(errors), file=sys.stderr)
                return 1
        res = init_project(repo, cfg, overrides=new_overrides, force_project=a.force_project)
    except (ConfigError, InitError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Created {len(res.created)} file(s), kept {len(res.kept)} existing.")
    for k in res.kept:
        print(f"  kept: {k}")
    for w in res.warnings:
        print("WARNING: " + w)
    if res.suggestion:
        shown = res.suggestion.command or "(none) " + res.suggestion.reason
        print(f"Suggested validation command (confirm at task approval): {shown}")
        if res.suggestion.note:
            print("  note: " + res.suggestion.note)
    else:
        print("No validation command detected; supply one at task approval.")
    print(
        ".gitignore updated (caokit block). Review `git status`, then commit contracts/ yourself."
    )
    if cfg.project:
        repo_abs = Path(a.repo).resolve()
        print(f"Project '{cfg.project}': profiles are namespaced. Next:")
        print(f"  caokit install --project {repo_abs}")
        print("  caokit server    # in another terminal, if it is not running")
        print(f"  caokit launch {repo_abs}")
    return 0


def cmd_tasks(a: argparse.Namespace) -> int:
    """Run ``caokit tasks [list|archive]``. Listing also accepts and archives.

    Args:
        a: Parsed arguments (``action``, ``repo``, ``all``, ``delete``).

    Returns:
        0 on success, 1 if the folder is missing or the dependencies loop.
    """
    action, repo_arg = a.action, a.repo
    if action not in ("list", "archive", "prune", "policy", "schedule"):  # bare repo means list
        action, repo_arg = "list", action
    repo = Path(repo_arg).resolve()
    try:
        if action in ("prune", "policy", "schedule"):
            return _tasks_retention(action, repo, a)
        if action == "archive":
            done = archive_finished(repo, delete=a.delete)
            verb = "Deleted" if a.delete else "Archived"
            print(f"{verb} {len(done)} finished task(s).")
            for t in done:
                print(f"  {t.id} ({t.state})")
            _list_in_passing(repo)
            return 0
        _bring_tasks_up_to_date(repo)
        print(format_tasks(with_blockers(load_tasks(repo)), show_all=a.all))
    except (TaskError, ConfigError, schedule.ScheduleError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


def _accept_in_passing(repo: Path) -> None:
    """Accept merged tasks before a listing. A failure never hides the listing.

    Raises:
        TaskError: The project has no tasks folder.
    """
    try:
        found = accept_merged(repo)
    except (OSError, UnicodeError) as e:
        print(f"warning: could not record merged tasks: {e}", file=sys.stderr)
        return
    for m in found:
        if m.held:
            print(
                f"{m.task.id} is merged but not accepted: {m.held}. Tell the General.",
                file=sys.stderr,
            )
        else:
            print(f"Accepted {m.task.id}: {m.evidence}.", file=sys.stderr)


def _archive_in_passing(repo: Path) -> None:
    """Archive finished tasks before a listing. A failure never hides the listing.

    Raises:
        TaskError: The project has no tasks folder.
    """
    try:
        done = archive_finished(repo)
    except OSError as e:
        print(f"warning: could not archive finished tasks: {e}", file=sys.stderr)
        return
    if done:
        print("Archived " + ", ".join(t.id for t in done) + ".", file=sys.stderr)


def _list_in_passing(repo: Path) -> None:
    """Write ``TASKS.md``. A failure stops nothing: the next write catches up.

    Raises:
        TaskError: The project has no tasks folder.
    """
    try:
        write_list(repo)
    except OSError as e:
        print(f"warning: could not write .caokit/TASKS.md: {e}", file=sys.stderr)


def _bring_tasks_up_to_date(repo: Path) -> None:
    """Accept merged tasks, archive finished ones and list the open ones in ``TASKS.md``.

    Raises:
        TaskError: The project has no tasks folder.
    """
    _accept_in_passing(repo)
    _archive_in_passing(repo)
    _list_in_passing(repo)


def _run(argv: Sequence[str]) -> int:
    """Run ``argv`` with the terminal attached and return its exit code (127 if not found)."""
    try:
        return subprocess.call(list(argv))
    except FileNotFoundError:
        print(f"error: command not found: {argv[0]}", file=sys.stderr)
        return 127


def _capture(argv: Sequence[str]) -> tuple[int, str]:
    """Run ``argv`` quietly and return ``(exit code, output)``; ``(127, "")`` if missing."""
    try:
        r = subprocess.run(
            list(argv), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False
        )
    except FileNotFoundError:
        return 127, ""
    return r.returncode, r.stdout


def _run_tee(argv: Sequence[str]) -> tuple[int, str]:
    """Run ``argv``, echoing its output line by line, and return ``(exit code, output)``.

    For commands that do not need the terminal (a headless launch) but whose output has to be
    inspected: ``cao`` reports some failures as an ``Error:`` line with exit code 0.
    """
    try:
        proc = subprocess.Popen(
            list(argv), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
    except FileNotFoundError:
        print(f"error: command not found: {argv[0]}", file=sys.stderr)
        return 127, ""
    lines = []
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        lines.append(line)
    return proc.wait(), "".join(lines)


def _how_to_answer(session: str) -> str:
    """Say how to answer a prompt the General shows in its own terminal."""
    return (
        f"Answer it with `tmux attach -t {session}` (detach again with Ctrl-b d), "
        "then continue with `caokit send`."
    )


def _session_of(a: argparse.Namespace) -> tuple[Path, str, str]:
    """Resolve ``(project, effective_general_profile, session_name)`` for a repo argument.

    Raises:
        ConfigError: If the user-level or project config is invalid.
    """
    repo = Path(a.repo).resolve()
    cfg, _ = resolve_project(repo, load_config(a.config), None, [])
    general = profile_name("general", cfg.roles["general"].tool, cfg.project)
    return repo, general, session_name(repo, cfg.project)


@dataclass
class _Launch:
    """A checked request to start a project's General."""

    repo: Path
    general: str
    name: str
    prompt: str | None


def _check_launch(a: argparse.Namespace) -> _Launch:
    """Check everything a launch needs, without starting anything.

    Raises:
        ConfigError: If the user-level or project config is invalid.
        ValueError: If the project or prompt file is unusable.
        OSError: If the prompt file cannot be read.
    """
    repo, general, name = _session_of(a)
    if not repo.is_dir():
        raise ValueError(f"project directory does not exist: {repo}")
    if worktrees_enabled(repo):
        errors, warnings = worktrees.problems(repo)
        if errors:
            raise ValueError("worktrees are on but unusable:\n  " + "\n  ".join(errors))
        for w in warnings:
            print(f"warning: {w}", file=sys.stderr)
    prompt = None
    if a.prompt_file:
        prompt = Path(a.prompt_file).read_text(encoding="utf-8")
        if not prompt.strip():
            raise ValueError(f"prompt file is empty: {a.prompt_file}")
    return _Launch(repo, general, name, prompt)


def _folder_line(f: worktrees.Folder) -> str:
    """Return one line on a folder: its ID, its branch and what is not committed."""
    state = "; ".join(losses(f)) or "everything committed"
    return f"  {f.id}  {f.branch or 'no branch'}  {state}"


_KEPT_NOTE = "caokit-kept-folders"


def _announce_unsaved(req: _Launch) -> None:
    """Tell the human and the General which stopped workers left unsaved work.

    The General reads it with its first message, or in the report inbox if there is none.
    """
    for old in (req.repo / INBOX).glob(f"*-{_KEPT_NOTE}.md"):
        old.unlink(missing_ok=True)  # an earlier launch's list that nobody read
    unsaved = [f for f in worktrees.list_folders(req.repo) if f.unsaved and not is_running(f.id)]
    if not unsaved:
        return
    lines = "\n".join(_folder_line(f) for f in unsaved)
    verb = "has" if len(unsaved) == 1 else "have"
    print(f"{count(len(unsaved), 'kept folder')} {verb} UNSAVED work:\n{lines}")
    note = (
        "From caokit: these worker folders were kept from an earlier session and hold unsaved "
        "work. Their workers are gone.\n"
        + "\n".join(f"{_folder_line(f)}  {f.path}" for f in unsaved)
        + "\nAsk the human before you continue one, then follow `Continuing a kept folder` in your "
        "instructions."
    )
    if req.prompt is not None:
        req.prompt += "\n\n" + note
    elif watches_inbox(req.general, agents_dir()):
        post(req.repo, _KEPT_NOTE, note)
    else:
        print("Tell the General about it, or see `caokit worktrees`.")
        return
    print("The General gets this list too. Ask it to continue the work, or see `caokit worktrees`.")


_LONG_NOTES = 10_000  # bytes, about 2,500 tokens


def _prepare_notes(req: _Launch) -> None:
    """Bring the files the General starts from up to date, before it reads them."""
    if (req.repo / ".caokit" / "tasks").is_dir():
        _bring_tasks_up_to_date(req.repo)
    notes = req.repo / ".caokit" / "BACKLOG.md"
    size = notes.stat().st_size if notes.is_file() else 0
    if size > _LONG_NOTES:
        print(
            f"BACKLOG.md is long ({size // 1000} KB), and the General reads it at the start. "
            "Ask it to move old notes to another file."
        )


def _show_pet(session: str, demo: bool = False) -> int:
    """Put the desktop pet on the screen and return the exit code. A failure stops nothing else."""
    try:
        print(start_pet(session, demo))
    except (PetError, OSError, subprocess.TimeoutExpired) as e:
        print(f"error: no pet: {e}", file=sys.stderr)
        return 1
    return 0


def _start(req: _Launch, a: argparse.Namespace) -> int:
    """Start the General of a checked request and return the exit code."""
    sessions = _capture(["tmux", "list-sessions", "-F", "#{session_name}"])[1].splitlines()
    if session_id(req.name) not in sessions and (previous := reset_team(req.repo)):
        print(f"New session, so TEAM.md starts empty. The last one is in .caokit/{previous.name}.")
    _prepare_notes(req)
    _announce_unsaved(req)
    if a.pet:
        # Now, because an attached launch keeps the terminal. It sleeps until the General is up.
        _show_pet(session_id(req.name))
    argv = build_launch_argv(
        req.repo,
        req.general,
        req.name,
        prompt=req.prompt,
        headless=a.headless,
        auto_approve=a.auto_approve,
        wait=not a.no_wait,
    )
    if not a.headless:
        return _run(argv)  # attaches to tmux, so it needs the terminal
    code, out = _run_tee(argv)
    if "was not delivered" in out:
        # cao exits 0 here: the General's CLI opened on a menu (a login, trust or feature
        # prompt) and the launch prompt never reached it.
        print(
            "error: the General is waiting on an interactive prompt, so the launch prompt "
            f"was not delivered.\n{_how_to_answer(session_id(req.name))}",
            file=sys.stderr,
        )
        return code or 1
    return code


def cmd_launch(a: argparse.Namespace) -> int:
    """Run ``caokit launch [repo]``: start the project's General in a CAO session.

    Args:
        a: Parsed arguments (``repo``, ``prompt_file``, ``headless``, ``auto_approve``).

    Returns:
        The exit code of ``cao launch``, or 1 if the project or prompt file is unusable.
    """
    try:
        return _start(_check_launch(a), a)
    except (ConfigError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def cmd_restart(a: argparse.Namespace) -> int:
    """Run ``caokit restart [repo]``: stop the session, then start a new General.

    The launch is checked first, so a typo in it does not cost a running session.
    """
    try:
        req = _check_launch(a)
        code = _stop_session(req.repo, session_id(req.name), a.dry_run)
        if a.dry_run:
            print("Then a new General would start.")
            return code
        if code != 0:
            print("error: the session did not stop, so nothing was started.", file=sys.stderr)
            return code
        print("Starting a new General...")
        return _start(req, a)
    except (ConfigError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def cmd_status(a: argparse.Namespace) -> int:
    """Run ``caokit status [repo]``: list sessions and show this project's workers."""
    try:
        _, _, name = _session_of(a)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    codes = [_run(argv) for argv in build_status_argv(session_id(name))]
    return max(codes)


def cmd_pet(a: argparse.Namespace) -> int:
    """Run ``caokit pet [repo]``: put the project's desktop pet on the screen."""
    try:
        _, _, name = _session_of(a)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return _show_pet(session_id(name), a.demo)


def cmd_send(a: argparse.Namespace) -> int:
    """Run ``caokit send MESSAGE [--repo R]``: message the project's General."""
    try:
        _, _, name = _session_of(a)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    sid = session_id(name)
    code = _run(build_send_argv(sid, a.message, a.timeout))
    if code != 0 and "waiting_user_answer" in _capture(["cao", "session", "status", sid])[1]:
        # `cao session send` cannot answer a menu, so it times out without showing the question.
        screen = _capture(["tmux", "capture-pane", "-p", "-t", sid])[1]
        tail = [line.rstrip() for line in screen.splitlines() if line.strip()][-25:]
        print(
            "The General is waiting on an interactive question, which `caokit send` cannot "
            "answer. Its screen:\n\n  " + "\n  ".join(tail) + f"\n\n{_how_to_answer(sid)}",
            file=sys.stderr,
        )
    return code


def cmd_stop(a: argparse.Namespace) -> int:
    """Run ``caokit stop [repo]``: stop the project's agents and keep their folders."""
    try:
        repo, general, name = _session_of(a)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if a.worker:
        watched = watches_inbox(general, agents_dir())
        return _stop_worker(repo, session_id(name), a.worker, watched, a.dry_run)
    return _stop_session(repo, session_id(name), a.dry_run)


def _terminals(session: str) -> list[str] | None:
    """Return the terminal IDs of ``session``, the General first; None without an answer."""
    out = _capture(["curl", "-s", "-m", "10", f"{api_base()}/sessions/{session}/terminals"])[1]
    try:
        return [str(t["id"]) for t in json.loads(out)]
    except (ValueError, TypeError, KeyError):
        return None


def _print_kept(repo: Path, verb: str) -> bool:
    """List the workers' folders after ``verb``; return True if one has unsaved files."""
    folders = worktrees.list_folders(repo)
    if folders:
        print(f"{verb} {count(len(folders), 'folder')}:")
        print("\n".join(_folder_line(f) for f in folders))
    return any(f.unsaved for f in folders)


def _stop_session(repo: Path, session: str, dry_run: bool) -> int:
    """Stop every agent of ``session`` and keep every folder; return the exit code."""
    ids = _terminals(session)
    agents = "the session" if ids is None else count(len(ids), "agent")
    if dry_run:
        print(f"Would stop {agents}.")
        _print_kept(repo, "Would keep")
        print("Dry run: nothing was stopped or changed.")
        return 0
    try:
        worktrees.protect(repo)
    except worktrees.ProtectError as e:
        print(f"error: nothing was stopped: {e}", file=sys.stderr)
        return 1
    print(f"Stopping {agents}. This can take a few minutes.\nEvery worker folder stays as it is.")
    code = _run(build_stop_argv(session))
    if code != 0:
        # CAO may still be working on it, so the folders stay protected.
        print("The session may still be running. No folder was deleted.", file=sys.stderr)
        return code
    worktrees.release(repo, ids or [])
    print("Stopped.")
    if _print_kept(repo, "Kept"):
        print("Unsaved means not committed. The files are in .cao/worktrees/<id>.")
    print("See folders with `caokit worktrees`. Delete finished ones with `caokit cleanup`.")
    return 0


def _stop_worker(repo: Path, session: str, worker: str, watched: bool, dry_run: bool) -> int:
    """Stop one worker terminal of ``session`` through the CAO server; the session stays up.

    The General cannot do this while its handoff to that worker is still running, and
    ``cao`` has no command for it. The General is told afterwards: through the project's report
    inbox if it is ``watched``, or else through its CAO inbox.
    The first terminal of a session is its General, which
    is refused: ``caokit stop`` without ``--worker`` is the way to end the session.
    """
    base = api_base()
    ids = _terminals(session)
    if ids is None:
        print(
            f"error: could not list the terminals of {session}. Is the session running "
            "(`caokit status`) and the server up (`caokit server`)?",
            file=sys.stderr,
        )
        return 1
    workers = ", ".join(ids[1:]) or "none"
    if ids and worker == ids[0]:
        print(
            f"error: {worker} is the General, not a worker. `caokit stop` without --worker "
            "ends the whole session.",
            file=sys.stderr,
        )
        return 1
    if worker not in ids:
        print(f"error: no worker {worker} in {session}. Workers: {workers}", file=sys.stderr)
        return 1
    folder = next(iter(worktrees.list_folders(repo, {worker})), None)
    state = (
        f"{folder.path} ({'; '.join(losses(folder)) or 'everything committed'})" if folder else ""
    )
    if dry_run:
        print(
            f"Would stop worker {worker}." + (f"\nWould keep its folder: {state}" if folder else "")
        )
        print("Dry run: nothing was stopped or changed.")
        return 0
    try:
        worktrees.protect(repo, {worker})
    except worktrees.ProtectError as e:
        print(f"error: nothing was stopped: {e}", file=sys.stderr)
        return 1
    argv = ["curl", "-s", "-m", "60", "-o", "/dev/null", "-w", "%{http_code}", "-X", "DELETE"]
    http = _capture([*argv, f"{base}/terminals/{worker}"])[1].strip()
    if http != "200":
        print(f"error: the CAO server answered {http or 'nothing'} to the stop", file=sys.stderr)
        return 1
    worktrees.release(repo, {worker})
    print(f"Stopped worker {worker}. The session and the General are still running.")
    if folder:
        print(f"Its folder was kept: {state}")
    # The General's handoff to this worker keeps waiting, so say what happened. An inbox
    # message is delivered as soon as the General is idle; `cao session send` would be refused.
    note = (
        f"The owner stopped worker {worker} with `caokit stop --worker`. It will not report. "
        "Do not wait for it or redispatch its task; say what state the task is in and ask the "
        "owner what to do next." + (f" Its folder was kept: {state}." if folder else "")
    )
    if watched:
        post(repo, "caokit-stopped-" + worker, note)
        print("The General has been told; it reads the message when it is next idle.")
        return 0
    told = _capture(
        [
            *["curl", "-s", "-m", "30", "-o", "/dev/null", "-w", "%{http_code}", "-X", "POST"],
            *["-G", "--data-urlencode", "sender_id=caokit", "--data-urlencode", f"message={note}"],
            f"{base}/terminals/{ids[0]}/inbox/messages",
        ]
    )[1].strip()
    if told == "200":
        print("The General has been told; it reads the message when it is next idle.")
    else:
        print(
            "The General could not be told. Tell it yourself:\n"
            f'  caokit send "I stopped worker {worker}; do not wait for it."'
        )
    return 0


def cmd_reset(a: argparse.Namespace) -> int:
    """Run ``caokit reset``: back up CAO's state and reinstall CAO and the profiles.

    Args:
        a: Parsed arguments (``yes``, ``config``).

    Returns:
        0 on success or on a dry run, 1 if the config is invalid or a step fails.
    """
    try:
        cfg = load_config(a.config)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    home = cao_home()
    print("This will:")
    for i, step in enumerate(plan(cfg.expected_cao_version, home), 1):
        print(f"  {i}. {step}")
    if not a.yes:
        print("Dry run only. Nothing was changed; rerun with --yes to do it.")
        return 0

    def reinstall() -> None:
        try:
            res = install_profiles(cfg, home)
        except (InstallError, AdapterError) as e:
            raise ResetError(f"profile install failed: {e}") from e
        if res.failed:
            raise ResetError("profile install failed: " + ", ".join(res.failed))

    # Check everything that can be checked now: reset moves CAO's state and uninstalls CAO,
    # so a bad roster or a missing uv must stop it before the first destructive step.
    try:
        problems = check_roster(cfg).errors
    except AdapterError as e:
        problems = [str(e)]
    if not shutil.which("uv"):
        problems.append("`uv` is not on PATH, so CAO could not be reinstalled")
    if problems:
        print("error: not resetting:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1

    try:
        res = run_reset(
            cfg.expected_cao_version,
            home,
            Path.home() / ".gemini" / "config" / "mcp_config.json",
            Path.home(),
            install_profiles=reinstall,
            slow_runner=functools.partial(default_runner, timeout=900),
        )
    except ResetError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for step in res.steps:
        print("  " + step)
    print(f"Reset complete. Backup: {res.backup}")
    return 0


def cmd_role(a: argparse.Namespace) -> int:
    """Run ``caokit role list|add|remove``: manage roles beyond the four built-in ones.

    Args:
        a: Parsed arguments (``action``, ``name``, ``binding``, ``project``, ``source``,
            ``config``).

    Returns:
        0 on success, 1 if the role, config or roster is invalid, 2 on a usage error.
    """
    repo = Path(a.project).resolve() if a.project else None
    scope = f" --project {repo}" if repo else ""
    try:
        if a.action == "list":
            base = load_config(a.config)
            cfg = effective_config(repo, base) if repo else base
            for r in list_roles(cfg):
                kind = "built-in" if r.builtin else "custom"
                bound = "not bound (add it with `caokit role add`)"
                if r.binding:
                    b = r.binding
                    bound = f"{b.tool}:{b.model or '(tool default)'}"
                    if b.effort:
                        bound += f"@{b.effort}"
                print(f"{r.name:<12} {kind:<9} {bound}")
                if not r.builtin:
                    print(f"{'':<12} {r.file or 'role file missing'}")
            return 0
        if not a.name:
            print(f"error: `caokit role {a.action}` needs a role name", file=sys.stderr)
            return 2
        if a.action == "remove":
            path = remove_role(a.name, a.config, repo)
            print(f"Removed role {a.name} from {path}. Its role file was kept.")
            print(f"Next: caokit install{scope}   # then uninstall the old profile if unused")
            return 0
        if not a.binding:
            print(
                "error: `caokit role add NAME TOOL[:MODEL][@EFFORT]` needs a tool", file=sys.stderr
            )
            return 2
        res = add_role(a.name, parse_binding(a.binding), a.config, repo, a.source)
    except (ConfigError, RoleError, CompanyError) as e:
        print("error: " + str(e).replace("\n", "\n       "), file=sys.stderr)
        return 1
    for w in res.warnings:
        print("WARNING: " + w)
    made = "Created" if res.created else "Using existing"
    print(f"{made} role file {res.role_file}")
    print(f"Bound role {a.name} in {res.config_file}")
    print("Next:")
    if res.created:
        print(f"  edit {res.role_file}   # say what the role does and what it may touch")
    print(f"  caokit install{scope}")
    if not repo:
        print("  caokit init <repo>   # refreshes ROSTER.md in each project that should use it")
    return 0


def cmd_mcp(a: argparse.Namespace) -> int:
    """Run ``caokit mcp list|add|use|remove``: give a role extra MCP servers.

    Args:
        a: Parsed arguments (``action``, ``role``, ``name``, ``url``, ``command``,
            ``only``, ``project``, ``config``).

    Returns:
        0 on success, 1 if the config or roster is invalid, 2 on a usage error.
    """
    repo = Path(a.project).resolve() if a.project else None
    scope = f" --project {repo}" if repo else ""
    try:
        if a.action == "list":
            base = load_config(a.config)
            cfg = effective_config(repo, base) if repo else base
            found, mine = list_servers(cfg), list_claude_servers(cfg)
            for role, name, srv in found:
                print(f"{role:<10} {name:<20} {describe(srv)}")
            for role, entry in mine:
                print(f"{role:<10} {entry} (from your Claude Code)")
            if not (found or mine):
                print("No extra MCP servers. Add one with `caokit mcp add ROLE NAME --url URL`.")
            return 0
        if not (a.role and a.name):
            print(f"error: `caokit mcp {a.action}` needs a role and a server name", file=sys.stderr)
            return 2
        if a.action != "use" and a.only:
            print("error: --only goes with `caokit mcp use`", file=sys.stderr)
            return 2
        if a.action == "use":
            return _mcp_use(a, repo, scope)
        if a.action == "remove":
            if _uses_claude_server(a, repo):
                path = set_claude_server(a.role, a.name, (), a.config, repo).config_file
            else:
                path = remove_server(a.role, a.name, a.config, repo)
            print(f"Removed {a.name} from {a.role} in {path}")
            print(f"Next: caokit install{scope}")
            return 0
        if bool(a.url) == bool(a.command):
            print(
                "error: give the server as `--url URL` or as `-- COMMAND [ARG...]`, not both",
                file=sys.stderr,
            )
            return 2
        raw = {"url": a.url} if a.url else {"command": a.command[0], "args": a.command[1:]}
        server = parse_mcp_servers({a.name: raw}, "mcp_servers")[a.name]
        res = add_server(a.role, a.name, server, a.config, repo)
    except (ConfigError, McpError) as e:
        print("error: " + str(e).replace("\n", "\n       "), file=sys.stderr)
        return 1
    for w in res.warnings:
        print("WARNING: " + w)
    print(f"{a.role} can now use {a.name} ({describe(server)}); written to {res.config_file}")
    print(f"Next: caokit install{scope}")
    return 0


def _uses_claude_server(a: argparse.Namespace, repo: Path | None) -> bool:
    """Return True if the role's server ``a.name`` is one of its ``claude_servers`` only."""
    base = load_config(a.config)
    b = (effective_config(repo, base) if repo else base).roles.get(a.role)
    return (
        b is not None
        and a.name not in b.mcp_servers
        and any(s.partition("/")[0] == a.name for s in b.claude_servers)
    )


def _mcp_use(a: argparse.Namespace, repo: Path | None, scope: str) -> int:
    """Handle ``caokit mcp use``: let a role use a server from the human's own Claude Code."""
    if a.url or a.command or "/" in a.name:
        print(
            "error: `caokit mcp use` takes a name from `claude mcp list`, and --only for single "
            "tools",
            file=sys.stderr,
        )
        return 2
    tools = [t.strip() for t in a.only.split(",")] if a.only is not None else None
    entries = [a.name] if tools is None else [f"{a.name}/{t}" for t in tools]
    parse_claude_servers(entries, "server")
    res = set_claude_server(a.role, a.name, entries, a.config, repo)
    for w in res.warnings:
        print("WARNING: " + w)
    try:
        known = default_runner(["claude", "mcp", "get", a.name]).returncode == 0
    except (OSError, subprocess.SubprocessError):
        known = False
    if not known:
        print(f"WARNING: `claude mcp get {a.name!r}` does not find it; compare `claude mcp list`")
    print(f"{a.role} can now use {', '.join(entries)}; written to {res.config_file}")
    print(f"Next: caokit install{scope}")
    return 0


def cmd_worktrees(a: argparse.Namespace) -> int:
    """Run ``caokit worktrees [repo]``: show the folders and branches of workers.

    Nothing is changed: ``caokit cleanup`` deletes what is finished.
    """
    repo = Path(a.repo).resolve()
    try:
        on = worktrees_enabled(repo)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"worktrees: {'on' if on else 'off'}")
    folders, branches = worktrees.list_folders(repo), worktrees.list_branches(repo)
    print("Folders in .cao/worktrees:" if folders else "No worker folders.")
    for f in folders:
        print(_folder_line(f) + ("; agent running" if is_running(f.id) else ""))
    print("Branches:" if branches else "No cao/* branches.")
    for b in branches:
        unmerged = "cannot tell if merged" if b.ahead is None else count(b.ahead, "unmerged commit")
        print(f"  {b.name}  {'nothing to merge' if b.ahead == 0 else unmerged}")
    if any(b.ahead for b in branches):
        print("Merge a branch yourself: `git merge cao/<id>`.")
    if folders or branches:
        print("`caokit cleanup --dry-run` shows what can be deleted.")
    return 0


def _size(path: Path) -> str:
    """Return the size of a folder like ``3.3 GB``, or an empty string if ``du`` fails."""
    code, out = _capture(["du", "-sk", str(path)])
    kb = out.split("\t")[0]
    if code != 0 or not kb.isdigit():
        return ""
    size = float(kb)
    for unit in ("KB", "MB"):
        if size < 1000:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _print_cleanup(repo: Path, plan: cleanup.Plan) -> None:
    """Print what a cleanup deletes and what it keeps."""
    sizes = {f.id: _size(f.path) for f in worktrees.list_folders(repo)}
    print("Would delete:" if plan.folders or plan.branches else "Nothing to delete.")
    for f in plan.folders:
        lost = "; ".join(losses(f)) or "everything committed"
        shown = ", ".join(f.ignored[:5]) + (", ..." if len(f.ignored) > 5 else "")
        extra = f"; with git-ignored {shown}" if shown else ""
        print(f"  folder {f.id}  {sizes.get(f.id) or 'size unknown'}  {lost}{extra}")
    for name in plan.branches:
        print(f"  branch {name}  already merged")
    if plan.kept:
        print("Would keep:")
    for name, why in plan.kept:
        size = sizes.get(name.removeprefix("folder "), "")
        print(f"  {name}  {why}" + (f" ({size})" if size else ""))


def cmd_cleanup(a: argparse.Namespace) -> int:
    """Run ``caokit cleanup [repo]``: delete the folders and branches of finished workers.

    Args:
        a: Parsed arguments (``repo``, ``dry_run``, ``yes``, ``only``, ``discard``).

    Returns:
        0 on success or if nothing was deleted by choice, 1 if something could not be deleted,
        2 for a wrong use of the options.
    """
    repo = Path(a.repo).resolve()
    if a.discard and not a.only:
        print("error: --discard needs --only ID, so you name what to lose", file=sys.stderr)
        return 2
    try:
        plan = cleanup.plan_cleanup(repo, a.only, a.discard)
    except cleanup.CleanupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    _print_cleanup(repo, plan)
    if a.dry_run:
        print("Dry run: nothing was deleted.")
        return 0
    if not plan.folders and not plan.branches:
        return 0
    if not a.yes:
        if not sys.stdin.isatty():
            print("Nothing was deleted: nobody can answer here. Use --yes to delete.")
            return 0
        if input("Delete these? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing was deleted.")
            return 0
    deleted, failed = cleanup.apply_cleanup(repo, plan, a.only, a.discard)
    print(f"Deleted {count(len(deleted), 'item')}.")
    for name, why in failed:
        print(f"error: kept {name}: {why}", file=sys.stderr)
    return 1 if failed else 0


def cmd_server(a: argparse.Namespace) -> int:
    """Run ``caokit server``: start the CAO server in the foreground (Ctrl-C stops it)."""
    print("Starting the CAO server (tmux backend). Leave this terminal running.")
    return _run(["cao-server"])


def _caokit_exe() -> str:
    """Return the absolute path of the ``caokit`` executable, for a cron entry.

    Raises:
        ValueError: ``caokit`` is not on PATH and the running script is not a usable file.
    """
    found = shutil.which("caokit")
    if found:
        return str(Path(found).absolute())
    me = Path(sys.argv[0])
    if me.is_file() and me.suffix != ".py" and os.access(me, os.X_OK):
        return str(me.absolute())
    raise ValueError("cannot find the caokit executable on PATH; install it with `uv tool install`")


def _set_worktrees(repo: Path, on: bool) -> int:
    """Handle ``tasks policy --worktrees on|off``; turning it on needs a usable git repo."""
    if on:
        errors, warnings = worktrees.problems(repo)
        if errors:
            print("error: cannot use worktrees:\n  " + "\n  ".join(errors), file=sys.stderr)
            return 1
        for w in warnings:
            print(f"warning: {w}", file=sys.stderr)
    print(f"Wrote {set_worktrees(repo, on)}")
    print(
        "worktrees: on. Reinstall the profiles (`caokit install`) so the roles carry the worktree "
        "rules, then relaunch."
        if on
        else "worktrees: off"
    )
    return 0


def _tasks_retention(action: str, repo: Path, a: argparse.Namespace) -> int:
    """Handle ``tasks prune``, ``tasks policy`` and ``tasks schedule`` for one project.

    Raises:
        TaskError: The project has no tasks folder.
        ConfigError: The project file is missing or invalid.
        schedule.ScheduleError: The crontab could not be written.
    """
    if action == "policy":
        if a.worktrees is not None:
            return _set_worktrees(repo, a.worktrees == "on")
        if a.keep_archived_days is None:
            ov = load_overrides(repo)
            days = ov.keep_archived_days
            print(f"keep_archived_days: {days if days else 'not set (archived tasks are kept)'}")
            print(f"worktrees: {'on' if ov.worktrees else 'off'}")
            return 0
        print(f"Wrote {set_keep_archived_days(repo, a.keep_archived_days)}")
        return 0
    if action == "prune":
        days = a.days
        if days is not None and days < 1:
            raise ValueError("--days must be a whole number of days, at least 1")
        if days is None:
            days = load_overrides(repo).keep_archived_days
        if days is None:
            print(
                "error: no retention set. Pass --days N, or run "
                "`caokit tasks policy --keep-archived-days N`.",
                file=sys.stderr,
            )
            return 1
        old = prune_archive(repo, days, apply=a.yes)
        verb = "Deleted" if a.yes else "Would delete"
        print(f"{verb} {len(old)} archived task(s) older than {days} day(s).")
        for p in old:
            print(f"  {p.name}")
        if old and not a.yes:
            print("Dry run only. Rerun with --yes to delete them.")
        return 0
    # schedule
    if a.remove:
        removed = schedule.remove(repo)
        print("Removed the cron entry." if removed else "No cron entry for this project.")
        return 0
    line = schedule.cron_line(_caokit_exe(), repo, a.at)
    if a.install:
        if a.keep_archived_days is None and load_overrides(repo).keep_archived_days is None:
            print(
                "error: set a retention first with `caokit tasks policy --keep-archived-days N`; "
                "the scheduled prune fails without one.",
                file=sys.stderr,
            )
            return 1
        if a.keep_archived_days is not None:  # the cron line carries no --days, so save it
            print(f"Wrote {set_keep_archived_days(repo, a.keep_archived_days)}")
        schedule.install(line, repo)
        print("Installed daily cron entry:")
    else:
        print("Cron entry (add it with --install):")
    print("  " + line)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``caokit`` console script.

    Args:
        argv: Arguments without the program name; ``sys.argv[1:]`` if None.

    Returns:
        The process exit code of the chosen subcommand.
    """
    p = argparse.ArgumentParser(prog="caokit", description="CAO chain-of-command agent company kit")
    p.add_argument("--version", action="version", version="caokit " + __version__)
    p.add_argument(
        "--config",
        type=Path,
        default=None,
        help=f"path to caokit.toml (default: {default_path()})",
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="check CLIs, CAO and config").set_defaults(fn=cmd_doctor)
    co = sub.add_parser("company", help="manage the company roster").add_subparsers(
        dest="sub", required=True
    )
    cc = co.add_parser("create", help="write caokit.toml")
    for role in ROLES:
        cc.add_argument("--" + role, metavar="TOOL[:MODEL][@EFFORT]")
    cc.add_argument("--allow-soft-engineer", action="store_true")
    cc.add_argument("--allow-soft-general", action="store_true")
    cc.add_argument("--allow-single-provider", action="store_true")
    cc.add_argument("--force", action="store_true")
    cc.set_defaults(fn=cmd_company_create)
    ins = sub.add_parser("install", help="render and install CAO profiles")
    ins.add_argument(
        "--replace-legacy", action="store_true", help="back up stale CAO copies and retry"
    )
    ins.add_argument(
        "--remove-legacy", action="store_true", help="move old pre-v1 profiles to a backup"
    )
    ins.add_argument(
        "--project",
        metavar="REPO",
        help="install this project's namespaced profiles (needs .caokit/caokit.toml)",
    )
    ins.set_defaults(fn=cmd_install)
    un = sub.add_parser("uninstall", help="remove the roster's profiles from CAO")
    un.add_argument("--project", metavar="REPO", help="remove this project's namespaced profiles")
    un.add_argument("--yes", action="store_true", help="do it (default is a dry run)")
    un.set_defaults(fn=cmd_uninstall)
    ini = sub.add_parser("init", help="scaffold .caokit/ in a git repo")
    ini.add_argument("repo")
    ini.add_argument("--name", metavar="PROJECT", help="project slug; namespaces its profiles")
    ini.add_argument(
        "--override",
        action="append",
        default=[],
        metavar="ROLE=TOOL[:MODEL][@EFFORT]",
        help="override a role for this project (repeatable): ROLE=TOOL[:MODEL][@EFFORT]; "
        "ROLE=:MODEL keeps the tool, ROLE=@EFFORT changes only the effort",
    )
    ini.add_argument(
        "--force-project", action="store_true", help="overwrite an existing .caokit/caokit.toml"
    )
    ini.set_defaults(fn=cmd_init)
    ro = sub.add_parser("role", help="list, add or remove custom roles")
    ro.add_argument("action", choices=["list", "add", "remove"])
    ro.add_argument("name", nargs="?", help="custom role name: lowercase letters and digits")
    ro.add_argument(
        "binding", nargs="?", metavar="TOOL[:MODEL][@EFFORT]", help="add: what fills the role"
    )
    ro.add_argument("--project", metavar="REPO", help="act on this project, not the user level")
    ro.add_argument("--from", dest="source", metavar="FILE", help="add: copy this role file")
    ro.set_defaults(fn=cmd_role)
    mc = sub.add_parser("mcp", help="list, add, use or remove a role's extra MCP servers")
    mc.add_argument("action", choices=["list", "add", "use", "remove"])
    mc.add_argument("role", nargs="?", help="role the server is for, e.g. engineer")
    mc.add_argument(
        "name",
        nargs="?",
        help="add: a new name (lowercase letters, digits, -); use: a name from `claude mcp list`",
    )
    mc.add_argument("command", nargs="*", help="add: after `--`, a local server's command and args")
    mc.add_argument("--url", help="add: an http(s) server's address, instead of a command")
    mc.add_argument("--only", metavar="TOOL,...", help="use: only these tools of the server")
    mc.add_argument("--project", metavar="REPO", help="act on this project, not the user level")
    mc.set_defaults(fn=cmd_mcp)
    tk = sub.add_parser("tasks", help="list open tasks and blockers, or archive finished ones")
    tk.add_argument(
        "action",
        nargs="?",
        default="list",
        help="list (default), archive, prune, policy or schedule",
    )
    tk.add_argument("repo", nargs="?", default=".")
    tk.add_argument("--all", action="store_true", help="list: include finished tasks")
    tk.add_argument("--delete", action="store_true", help="archive: delete instead of moving")
    tk.add_argument("--days", type=int, help="prune: keep archived tasks this many days")
    tk.add_argument("--yes", action="store_true", help="prune: delete (default is a dry run)")
    tk.add_argument(
        "--keep-archived-days", type=int, metavar="N", help="policy: set the retention in days"
    )
    tk.add_argument(
        "--worktrees",
        choices=("on", "off"),
        help="policy: give each source-changing task its own git worktree (CAO use_worktree)",
    )
    tk.add_argument("--install", action="store_true", help="schedule: add the daily cron entry")
    tk.add_argument("--remove", action="store_true", help="schedule: remove the cron entry")
    tk.add_argument("--at", default=schedule.DEFAULT_TIME, help="schedule: time of day, HH:MM")
    tk.set_defaults(fn=cmd_tasks)
    lc = sub.add_parser("launch", help="start the project's General in a CAO session")
    lc.set_defaults(fn=cmd_launch)
    rt = sub.add_parser("restart", help="stop the project's session, then launch it again")
    rt.add_argument("--dry-run", action="store_true", help="show what would happen and stop there")
    rt.set_defaults(fn=cmd_restart)
    for q in (lc, rt):
        q.add_argument("repo", nargs="?", default=".")
        q.add_argument("--prompt-file", metavar="FILE", help="send this file as the first message")
        q.add_argument("--headless", action="store_true", help="start detached")
        q.add_argument("--auto-approve", action="store_true", help="skip CAO's launch confirmation")
        q.add_argument("--pet", action="store_true", help="also show the desktop pet")
        q.add_argument(
            "--async",
            dest="no_wait",
            action="store_true",
            help="with --headless and --prompt-file: return once the prompt is delivered "
            "instead of waiting up to 300s for the reply",
        )
    wt = sub.add_parser("worktrees", help="list the workers' folders and branches")
    wt.add_argument("repo", nargs="?", default=".")
    wt.set_defaults(fn=cmd_worktrees)
    cl = sub.add_parser("cleanup", help="delete the folders and branches of finished workers")
    cl.add_argument("repo", nargs="?", default=".")
    how = cl.add_mutually_exclusive_group()
    how.add_argument("--dry-run", action="store_true", help="show the list and delete nothing")
    how.add_argument("--yes", action="store_true", help="delete without asking")
    cl.add_argument(
        "--only", action="append", default=[], metavar="ID", help="only this worker (repeatable)"
    )
    cl.add_argument(
        "--discard",
        action="store_true",
        help="with --only: delete the folder even if it has unsaved work or .env files",
    )
    cl.set_defaults(fn=cmd_cleanup)
    st = sub.add_parser("status", help="show sessions and this project's workers")
    st.add_argument("repo", nargs="?", default=".")
    st.set_defaults(fn=cmd_status)
    pt = sub.add_parser("pet", help="put a small general on your desktop that calls you")
    pt.add_argument("repo", nargs="?", default=".")
    pt.add_argument("--demo", action="store_true", help="show its moods in turn; sends nothing")
    pt.set_defaults(fn=cmd_pet)
    sd = sub.add_parser("send", help="send a message to the project's General")
    sd.add_argument("message")
    sd.add_argument("--repo", default=".")
    sd.add_argument("--timeout", type=int, default=600)
    sd.set_defaults(fn=cmd_send)
    sp = sub.add_parser("stop", help="stop the project's agents; their folders stay")
    sp.add_argument("repo", nargs="?", default=".")
    sp.add_argument(
        "--worker",
        metavar="ID",
        help="stop only this worker (ID from `caokit status`); the session stays up",
    )
    sp.add_argument("--dry-run", action="store_true", help="show what would happen and stop there")
    sp.set_defaults(fn=cmd_stop)
    rs = sub.add_parser("reset", help="back up CAO state, then reinstall CAO and the profiles")
    rs.add_argument("--yes", action="store_true", help="do it (default is a dry run)")
    rs.set_defaults(fn=cmd_reset)
    sub.add_parser("server", help="start the CAO server").set_defaults(fn=cmd_server)
    a = p.parse_args(argv)
    code: int = a.fn(a)  # each subcommand registered its handler via set_defaults(fn=...)
    return code


if __name__ == "__main__":
    sys.exit(main())
