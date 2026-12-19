"""Append rows to a project's ``.caokit/DECISIONS.md``."""

from pathlib import Path

HEADER = "# Decision Log\n\n| Date | Decision | Evidence | Human approval |\n|---|---|---|---|\n"


def append_decision(
    repo: Path, today: str, decision: str, evidence: str, approval: str, once: str | None = None
) -> bool:
    """Add a row to the decision log, creating the log if there is none.

    Args:
        repo: Project root.
        today: Date for the row, ``YYYY-MM-DD``.
        decision: What was decided.
        evidence: What backs it.
        approval: Who approved it.
        once: If the log already contains this text, write nothing, so a retry after a
            crash does not log twice.

    Returns:
        True if a row was written.
    """
    log = Path(repo) / ".caokit" / "DECISIONS.md"
    text = log.read_text(encoding="utf-8") if log.exists() else HEADER
    if once and once in text:
        return False
    cells = (
        c.replace("|", "\\|").replace("\n", " ") for c in (today, decision, evidence, approval)
    )
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"{text.rstrip()}\n| {' | '.join(cells)} |\n", encoding="utf-8")
    return True
