"""Ticket provider boundary: SQLite mock by default, generic idempotent HTTP adapter optionally.

A production ticket vendor usually has a different payload/response schema. Adapt the
HTTP mapping in GenericHttpTicketingAdapter to that vendor before enabling it.
"""
from __future__ import annotations

import json
import os
import socket
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin
from urllib.request import Request, urlopen

import storage


class TicketingAdapter(Protocol):
    def create_ticket(self, *, user: str, category: str, priority: str, summary: str,
                      idempotency_key: str, simulate_timeout_after_create: bool = False, fingerprint: str | None = None) -> dict[str, Any]: ...

    def get_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None: ...


class SQLiteMockTicketingAdapter:
    """Local SQLite ticket provider used for the assessment and offline demos."""
    def create_ticket(self, *, user: str, category: str, priority: str, summary: str,
                      idempotency_key: str, simulate_timeout_after_create: bool = False, fingerprint: str | None = None) -> dict[str, Any]:
        return storage.create_ticket(
            user=user, category=category, priority=priority, summary=summary,
            idempotency_key=idempotency_key,
            simulate_timeout_after_create=simulate_timeout_after_create,
            fingerprint=fingerprint,
        )

    def get_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        return storage.get_ticket_by_key(idempotency_key)


class GenericHttpTicketingAdapter:
    """Generic REST contract; configure only for an API supporting idempotency keys.

    Expected create response: {"ticket_id": "..."} (or {"key": "..."}).
    Expected lookup response: the same shape, or HTTP 404 if no ticket exists.
    """
    def __init__(self) -> None:
        self.base_url = os.getenv("TICKETING_API_BASE_URL", "").rstrip("/")
        self.token = os.getenv("TICKETING_API_TOKEN", "")
        self.create_path = os.getenv("TICKETING_CREATE_PATH", "/tickets")
        self.lookup_path = os.getenv("TICKETING_LOOKUP_PATH", "/tickets/by-idempotency/{key}")
        if not self.base_url or not self.token:
            raise RuntimeError("HTTP ticketing mode requires TICKETING_API_BASE_URL and TICKETING_API_TOKEN")

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None,
                 idempotency_key: str | None = None) -> dict[str, Any] | None:
        url = urljoin(self.base_url + "/", path.lstrip("/"))
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        request = Request(url, data=body, headers=headers, method=method)
        try:
            with urlopen(request, timeout=8) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code == 409 and method == "POST":
                return self.get_by_idempotency_key(idempotency_key or "")
            raise RuntimeError(f"Ticket provider returned HTTP {exc.code}") from None
        except (TimeoutError, socket.timeout, URLError) as exc:
            # Do not include the URL, request body or credentials in the exception text.
            raise TimeoutError("Ticket provider request timed out or connection failed") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise RuntimeError("Ticket provider returned invalid JSON") from None

    @staticmethod
    def _normalise_ticket(payload: dict[str, Any] | None) -> dict[str, Any] | None:
        if not payload:
            return None
        ticket_id = payload.get("ticket_id") or payload.get("key") or payload.get("id")
        if not ticket_id:
            raise RuntimeError("Ticket provider response has no ticket_id/key/id")
        return {**payload, "ticket_id": str(ticket_id)}

    def create_ticket(self, *, user: str, category: str, priority: str, summary: str,
                      idempotency_key: str, simulate_timeout_after_create: bool = False, fingerprint: str | None = None) -> dict[str, Any]:
        payload = {"user": user, "category": category, "priority": priority, "summary": summary}
        result = self._request("POST", self.create_path, payload, idempotency_key)
        ticket = self._normalise_ticket(result)
        if not ticket:
            raise RuntimeError("Ticket provider did not confirm ticket creation")
        return ticket

    def get_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        path = self.lookup_path.format(key=quote(idempotency_key, safe=""))
        return self._normalise_ticket(self._request("GET", path))


def get_ticketing_adapter() -> TicketingAdapter:
    mode = os.getenv("TICKETING_MODE", "mock").strip().lower()
    if mode == "http":
        return GenericHttpTicketingAdapter()
    return SQLiteMockTicketingAdapter()
