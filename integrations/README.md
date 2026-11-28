# Enterprise integration boundary

## Microsoft Teams

`teams_adapter.py` maps an authenticated Bot Framework message activity to the existing `process_message()` workflow and formats a reply activity. It intentionally requires `authenticated=True`; set this only after a deployed HTTPS endpoint has validated the Bot Framework JWT and tenant/app identity. Do not expose this Python helper directly to the public internet.

Configure `TEAMS_USER_MAP_JSON` as a mapping from verified Microsoft Entra ID `aadObjectId` values to the internal mock employee aliases, for example:

```env
TEAMS_USER_MAP_JSON={"<verified-aad-object-id>":"amit.s"}
```

The app does not include an actual Teams bot registration, tenant credentials, public HTTPS endpoint, or Bot Framework token validator. Those are deployment-specific and must be configured in Azure/Microsoft 365.

## Ticketing provider

`ticketing.py` defines the provider boundary. The default `TICKETING_MODE=mock` writes to SQLite. An optional generic REST adapter is available with:

```env
TICKETING_MODE=http
TICKETING_API_BASE_URL=https://your-ticket-api.example
TICKETING_API_TOKEN=your-service-token
TICKETING_CREATE_PATH=/tickets
TICKETING_LOOKUP_PATH=/tickets/by-idempotency/{key}
```

The HTTP API must support `Idempotency-Key` on create and a lookup endpoint by that key. Create must return JSON containing `ticket_id`, `key`, or `id`; lookup returns the same shape or HTTP 404. Vendor payloads (for example, Jira Service Management or ServiceNow) differ, so adapt the mapping in `GenericHttpTicketingAdapter` before using a real vendor. The demo remains on the SQLite mock unless explicitly configured.
