"""The chat notice for a folder's own Claude Code settings files that a session left out.

A Claude session leaves out ``<folder>/.claude/settings.json`` and a project-owned
``settings.local.json`` until the owner turns them on for that folder
(:mod:`kiro_crew.acp.claude_project_settings_gate`). One row per folder says so,
lists what the files would run or approve, and carries the same Turn on link as the
KAS project-hooks row (``website/src/pages/chat/ProjectHooksNotice.tsx``), whose
``on`` records the files' digests.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)


def claude_project_settings_text(paths: list[str], keys: list[str], *, on: bool) -> str:
    """The row's English: what is held, from where, and what turning it on does."""
    files = ", ".join(paths)
    if on:
        return (
            f"ℹ This folder's Claude Code settings ({files}) are turned on. "
            "They load from your next session, until the files change."
        )
    return (
        f"ℹ This folder's Claude Code settings are off in this session. {files} "
        f"sets {', '.join(keys)}, which can run commands on this computer or approve "
        "tools without asking you. Open Show commands to read them first. Turn on "
        "loads them from your next session."
    )


def notice_rows_by_folder(hold: Any) -> dict[str, dict[str, Any]]:
    """For each folder a held file belongs to: its paths, keys and command rows."""
    by_folder: dict[str, dict[str, Any]] = {}
    for held in hold.files:
        entry = by_folder.setdefault(str(held.folder), {"paths": [], "keys": [], "rows": []})
        entry["paths"].append(str(held.path))
        entry["keys"].extend(k for k in held.keys if k not in entry["keys"])
        entry["rows"].extend(held.hooks)
        entry["rows"].extend(held.values)
    return by_folder


async def surface_claude_project_settings(state: Any, slot: Any, client: Any) -> None:
    """One notice row per folder on a new Claude session whose folder settings are held.

    Best-effort: a failed check renders nothing rather than failing the turn.
    """
    from kiro_crew.agent_sdk.backends import ACP_BACKENDS_SEED_LOCAL_SETTINGS
    from kiro_crew.agent_sdk.capabilities import capabilities_of

    try:
        if capabilities_of(client).backend not in ACP_BACKENDS_SEED_LOCAL_SETTINGS:
            return
    except Exception:  # noqa: BLE001 - a notice must never fail a turn
        return
    await _surface_for_folder(state, slot, getattr(client, "cwd", ""))


async def offer_settings_for_refused_start(
    state: Any, slot: Any, exc: BaseException
) -> BaseException | None:
    """Show the Turn on row a chat refused for its held settings files needs.

    Only a ``ClaudeHeldProjectSettingsUnroutable`` gets it: an adapter too old to
    leave those files out refused the start, and turning them on lets the chat start
    as before. Returns that refusal worded for the chat when a row is shown, else
    ``None`` and the caller keeps *exc*.
    """
    from kiro_crew.agent_sdk.held_project_refusal import ClaudeHeldProjectSettingsUnroutable

    if not isinstance(exc, ClaudeHeldProjectSettingsUnroutable) or not exc.folder:
        return None
    shown = await _surface_for_folder(state, slot, exc.folder, again=True)
    return exc.with_prompt_shown() if shown else None


async def _surface_for_folder(state: Any, slot: Any, work_dir: Any, *, again: bool = False) -> int:
    """The rows for *work_dir*'s held files; returns how many folders have one in the chat.

    *again* shows a row this chat already showed once more, for a refused start whose
    text points at it.
    """
    from kiro_crew.acp.claude_project_settings_gate import folder_hold
    from kiro_crew.dashboard.chat_runner import (
        PROJECT_HOOKS_NOTICE_OFF,
        _project_hook_rows,
        _redact_display_text,
    )
    from kiro_crew.dashboard.chat_utils import SPEC_HOOKS_NOTICE_KIND
    from kiro_crew.dashboard.session_notice_marks import _session_notice_is_new
    from kiro_crew.dashboard.state import append_and_surface
    from kiro_crew.project_hooks_consent import folder_key

    try:
        if not isinstance(work_dir, str) or not work_dir:
            return 0
        hold = await asyncio.to_thread(folder_hold, work_dir)
        by_folder = notice_rows_by_folder(hold)
        keys_of = {f: await asyncio.to_thread(folder_key, f) for f in by_folder}
    except Exception:  # noqa: BLE001 - a notice must never fail a turn
        logger.debug("could not check the folder's Claude settings for the notice", exc_info=True)
        return 0
    shown = 0
    for folder, entry in by_folder.items():
        key = keys_of.get(folder)
        if not key:
            continue
        text = _redact_display_text(
            claude_project_settings_text(entry["paths"], entry["keys"], on=False)
        )
        if not _session_notice_is_new(slot, text, key) and not again:
            continue
        append_and_surface(
            state,
            slot,
            "notice",
            text,
            "msg msg-info",
            meta={
                "kind": SPEC_HOOKS_NOTICE_KIND,
                "project_hooks": PROJECT_HOOKS_NOTICE_OFF,
                "project_hooks_folder": key,
                # The card reads back this tier's state, not a KAS agent's hooks.
                "project_hooks_tier": "claude",
                "project_hooks_commands": _project_hook_rows(tuple(entry["rows"])),
                "project_hooks_saved_text": _redact_display_text(
                    claude_project_settings_text(entry["paths"], entry["keys"], on=True)
                ),
            },
        )
        shown += 1
    return shown
