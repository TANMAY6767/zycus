"""Microsoft Teams Bot Framework activity adapter.

Call handle_teams_activity only after your HTTPS endpoint has validated the
Bot Framework JWT/signature. This module intentionally does not pretend to
perform Microsoft identity validation itself.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable


def _user_map() -> dict[str, str]:
    raw = os.getenv("TEAMS_USER_MAP_JSON", "{}").strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("TEAMS_USER_MAP_JSON must be valid JSON") from None
    return data if isinstance(data, dict) else {}


def handle_teams_activity(
    activity: dict[str, Any],
    process_message_fn: Callable[..., dict[str, Any]],
    *,
    authenticated: bool = False,
) -> dict[str, Any] | None:
    """Convert an authenticated Teams message into a helpdesk response activity.

    The internal employee is mapped from the authenticated sender's AAD object ID,
    never from the message text or an employee alias supplied in the message body.
    """
    if not authenticated:
        raise PermissionError("Teams activity must pass Bot Framework authentication first")
    if activity.get("type") != "message":
        return None
    text = str(activity.get("text") or "").strip()
    sender = activity.get("from") or {}
    aad_id = str(sender.get("aadObjectId") or "")
    user = _user_map().get(aad_id)
    if not text:
        return {"type": "message", "text": "Please describe your IT issue."}
    if not user:
        return {"type": "message", "text": "Your Teams identity is not mapped to the IT directory. Please contact the helpdesk."}

    record = process_message_fn(user, text)
    response = {
        "type": "message",
        "text": record["response"],
        "replyToId": activity.get("id"),
        "channelData": {
            "conversation_id": record.get("id"),
            "outcome": record.get("outcome"),
            "ticket_id": record.get("ticket_id"),
            "article_id": record.get("article_id"),
        },
    }
    return response
