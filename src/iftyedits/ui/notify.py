"""Messages are toast notifications in the colour of their kind.

Errors are never shown as boxes on the page. Each toast starts with an empty, hidden link
whose address names its kind; the stylesheet colours the toast by it
(see :func:`iftyedits.ui.theme.toast_css`).
"""

from __future__ import annotations

from typing import Literal

import streamlit as st

from iftyedits.ui.theme import TOAST_MARK

SHOWN_KEY = "notify-shown"
Kind = Literal["error", "success", "warning", "info"]
ICONS: dict[Kind, str] = {
    "error": ":material/error:",
    "success": ":material/check_circle:",
    "warning": ":material/warning:",
    "info": ":material/info:",
}


def show(kind: Kind, message: object, *, icon: str = "") -> None:
    """One toast of ``kind``; errors and warnings stay longer."""
    st.toast(
        f"[\u200b]({TOAST_MARK}{kind}) {message}",
        icon=icon or ICONS[kind],
        duration="long" if kind in ("error", "warning") else "short",
    )


def error(message: object) -> None:
    """Report a failed action. Shown every time it is called."""
    show("error", message)


def success(message: object, *, icon: str = "") -> None:
    """Report something that worked."""
    show("success", message, icon=icon)


def warning(message: object) -> None:
    """Report something to look at."""
    show("warning", message)


def info(message: object) -> None:
    """Report something worth knowing."""
    show("info", message)


def error_once(message: object, *, key: str = "") -> None:
    """Report a lasting problem once per browser session, not on every redraw of the page."""
    token = key or str(message)
    shown: set[str] = st.session_state.setdefault(SHOWN_KEY, set())
    if token not in shown:
        shown.add(token)
        error(message)
