# IT Helpdesk AI Assistant — L1 to L4

A compact Streamlit helpdesk demo that accepts employee IT issues, classifies them, retrieves approved help articles, answers with citations or raises/refuses, and records reviewable decisions. It includes L1 core workflow, L2 retrieval/safety, L3 evaluation/persistence/human overrides, and L4 stretch features.

## Run locally (Windows PowerShell)

```powershell
pip install -r requirements.txt
Copy-Item .env.example .env   # then add your own keys and settings
streamlit run app.py
```

If upgrading from L3, copy your existing `.env` and `helpdesk.db` into this project folder before launching. The application performs additive SQLite migrations and preserves existing conversation/ticket/audit data. Do not overwrite or commit `.env` or `helpdesk.db`.

## Tests and evaluation

Run the original 11 assessment scenarios offline and deterministically:

```powershell
python evaluate.py
```

Run all L2, L3 and L4 unit tests:

```powershell
python -m unittest test_l2.py test_l3.py test_l4.py -v
```

The evaluator bypasses OpenAI/Weaviate intentionally; it is repeatable and free. Unit tests cover duplicate ticket suppression, timeout recovery, quota fallback, sentiment/deflection reporting, and the Teams adapter's authentication/mapping boundary.

## L4 stretch features

### 1. Duplicate-ticket detection

Before creating a SQLite mock ticket, the app checks for a recent open ticket with the same employee and category. It normalizes redacted issue summaries and compares exact fingerprints plus simple text similarity within a 24-hour window. When a likely duplicate is found, the conversation links to the existing ticket and records `duplicate_ticket_reused` in the audit trail. The matcher is intentionally conservative and should be tuned against real support data before production use.

### 2. Safe ticket retries

Each logical ticket-create operation gets one idempotency key. A timeout triggers a lookup by that same key; if the ticket is not visible, the app retries once with the same key, then performs a final reconciliation. It never generates a fresh key for an ambiguous retry. A second unresolved timeout fails closed with an error instead of claiming a ticket exists. Remote adapters must enforce idempotency server-side for this guarantee to hold.

### 3. Per-user AI usage and cost limits

Default limits are 30 AI-eligible requests per employee per day and a $0.25 estimated daily AI budget per employee. The app reserves an estimated amount before making provider calls, then records actual token usage and estimated USD cost after the call. When a user reaches either limit, the message is still processed through local retrieval and approved static KB answers; OpenAI/Weaviate calls are skipped.

Cost is estimated from reported OpenAI prompt/completion/embedding token counts and configurable per-million-token rates. The defaults use `gpt-6-luna` for short, high-volume response phrasing and correspond to its listed input/output rates plus `text-embedding-3-small` embedding rates at build time; update the rates whenever you change models or pricing. The one-time shared embedding cost used to index the static KB corpus is not attributed to an individual employee. These are monitoring estimates, not a billing ledger.

Environment settings:

```env
HELPDESK_DAILY_AI_REQUEST_LIMIT=30
HELPDESK_DAILY_AI_BUDGET_USD=0.25
OPENAI_CHAT_INPUT_USD_PER_1M=0.10
OPENAI_CHAT_OUTPUT_USD_PER_1M=0.50
OPENAI_EMBEDDING_USD_PER_1M=0.02
```

### 4. Deflection and sentiment reporting

The L4 Analytics tab reports the count and rate of bot deflection, duplicate tickets avoided, positive/neutral/negative message sentiment, per-user request counts, token usage and estimated cost. Deflection is defined here as `Answered` conversations with no linked ticket divided by all conversations. Sentiment is a transparent keyword heuristic for trend reporting only; it does not affect priority, refusal or safety decisions.

### 5. Microsoft Teams adapter boundary

`teams_adapter.py` accepts a Bot Framework message activity after authentication and maps the authenticated sender's Entra `aadObjectId` to the internal helpdesk user. It returns a Bot Framework-compatible reply activity. Configure `TEAMS_USER_MAP_JSON` with verified object IDs.

This project does not include a Teams bot registration, Microsoft tenant credentials, public HTTPS endpoint or Bot Framework JWT validator. The adapter requires `authenticated=True`; only a trusted endpoint that has validated Bot Framework authentication may set it. Do not expose the helper directly to the public internet.

### 6. Real ticketing adapter boundary

`ticketing.py` defines a provider interface. The default `TICKETING_MODE=mock` stores tickets in SQLite. An optional generic REST adapter can be enabled with:

```env
TICKETING_MODE=http
TICKETING_API_BASE_URL=https://your-ticket-api.example
TICKETING_API_TOKEN=your_service_token
TICKETING_CREATE_PATH=/tickets
TICKETING_LOOKUP_PATH=/tickets/by-idempotency/{key}
```

The compatible API must accept an `Idempotency-Key` header, return JSON with `ticket_id`, `key`, or `id`, and support lookup by idempotency key (HTTP 404 when no record exists). Jira Service Management, ServiceNow and other vendors use different auth/payload/response schemas; adapt `GenericHttpTicketingAdapter` to the chosen vendor before enabling it. No real external ticketing service is connected by default.

## Architecture and trust boundaries

1. The employee is selected from the trusted mock directory; employee identity is not taken from the message.
2. Secret masking runs before classification, embeddings, LLM calls, or persistence.
3. Code owns classification, refusal rules, priority defaults, confidence threshold, ticket creation and quota enforcement.
4. Weaviate/OpenAI embeddings are used when configured. Local lexical retrieval is the fallback.
5. The LLM can phrase an answer only after retrieval passes the category and confidence gates. The application adds citations. If the model is unavailable or over quota, approved static KB text is used.
6. SQLite persists redacted conversations, tickets, audit events and per-user usage estimates. Human overrides require a reason.
7. Sentiment is reporting-only. It is not allowed to escalate priority or authorize an unsafe action.

## Main files

- `app.py`: Streamlit UI, dashboard, L4 analytics, audit view.
- `helpdesk.py`: code-owned decision flow, ticket retries, duplicate checks, quotas.
- `storage.py`: SQLite persistence and migrations; connections close after every transaction.
- `ticketing.py`: SQLite mock and generic idempotent HTTP provider adapter.
- `teams_adapter.py`: authenticated Teams activity mapping helper.
- `retrieval.py`, `llm.py`, `security.py`: L2 retrieval/model/redaction.
- `evaluate.py`: 11 deterministic assessment scenarios.
- `test_l2.py`, `test_l3.py`, `test_l4.py`: automated tests.

## Known limitations

- The SQLite database is suitable for a local demo, not high-concurrency production deployment. Use a managed relational database and transactions for production.
- The duplicate matcher is heuristic. It may miss paraphrases or occasionally merge similar issues; add human review and tune thresholds using historical tickets.
- The generic HTTP ticket adapter is a contract example, not a vendor-specific Jira/ServiceNow integration. The remote service must honor idempotency keys.
- Teams authentication and hosting must be implemented in an authenticated HTTPS/Bot Framework endpoint before deployment.
- Agent identity in the Streamlit override form is a demo field, not SSO/RBAC.
- Cost estimates depend on manually configured model rates and exclude the one-time shared KB embedding operation.
- Sentiment is keyword-based, not a validated sentiment model.
- The audit log is append-only in the UI, but not cryptographically tamper-proof.
