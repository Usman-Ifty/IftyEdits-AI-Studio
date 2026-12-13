"""Display text for the daily queue page (no I/O)."""

from __future__ import annotations

from iftyedits.core import daily as dq
from iftyedits.storage.daily import QueueItem

LABELS = {
    dq.PROPOSED: ("Preparing", "warn"),
    dq.READY: ("Ready for your review", "good"),
    dq.APPROVED: ("Approved: send it to Upload", "good"),
    dq.REJECTED: ("Rejected", "muted"),
    dq.FAILED: ("Failed", "bad"),
}


def status_label(item: QueueItem) -> tuple[str, str]:
    """Readable status and pill tone."""
    return LABELS.get(item.status, (item.status, "muted"))


def worker_note(workers: list[str]) -> str:
    """Whether anything is running the queue in the background."""
    if workers:
        return (
            f"A background worker is running ({len(workers)}). It keeps going if this page closes."
        )
    return (
        "No background worker is running, so nothing is prepared until you start one with "
        "`uv run iftyedits worker` (the app's own `iftyedits ui` stops it when the app closes). "
        "Once `iftyedits worker` runs on its own, the page can stay closed."
    )


def health_lines(health: dict[str, str], workers: list[str]) -> list[str]:
    """What the worker last did, in plain words. Never claims more than was recorded."""
    lines = [worker_note(workers)]
    tick = health.get("last_tick", "")
    ok = health.get("last_success", "")
    lines.append(
        f"Last check: {tick}. Last clean run: {ok or 'never'}."
        if tick
        else "The queue has never run on this computer yet."
    )
    if health.get("last_error"):
        lines.append(f"Last problem: {health['last_error']}")
    return lines


def quality_note(missing: list[str]) -> str:
    """Whether the required checks are saved for an item."""
    if not missing:
        return "Audio and picture checks are saved."
    return "Still to check before approval: " + " and ".join(missing) + "."


def item_rows(items: list[QueueItem]) -> list[dict[str, str]]:
    """History table."""
    return [
        {
            "Day": i.plan_date,
            "Title": i.title,
            "Score": f"{i.score:.0f}",
            "Status": status_label(i)[0],
            "Attempts": str(i.attempts),
            "Last error": i.error or "-",
        }
        for i in items
    ]
