# IT Helpdesk AI Assistant — L3 Operations

A compact Streamlit helpdesk assistant implementing L1 and L2 plus L3 operations: repeatable evaluation of the 11 assessment scenarios, durable SQLite storage, human decision overrides, and an audit trail.

## Run the app

```powershell
pip install -r requirements.txt
```

Copy `.env.example` to `.env`, add your OpenAI key and (optionally) Weaviate Cloud URL/API key, then run:

```powershell
streamlit run app.py
```

The app stores conversations, mock tickets, and audit events in `helpdesk.db` beside the source files. SQLite is part of Python's standard library; no database server is required. Do not commit `.env` or `helpdesk.db`.

## Run the L3 evaluation

```powershell
python evaluate.py
```

The evaluator runs all 11 supplied assessment scenarios in **offline deterministic mode**. It deliberately bypasses OpenAI and Weaviate to avoid API cost and nondeterministic model decisions. It checks expected outcome/category, relevant article IDs, redaction, safe KB-07 content, prompt-injection handling, and scenario 9 timeout recovery/no duplicate ticket. It prints PASS/FAIL and writes `evaluation_results.txt`.

The evaluator uses a temporary SQLite database by default and does not modify the live app's `helpdesk.db`. Use `python evaluate.py --keep-db` only when you want a separate persistent `evaluation.db` for inspection.

## Tests

```powershell
python -m unittest test_l2.py test_l3.py -v
```

## L3 implementation

### 1. Evaluation

- `evaluate.py` contains the 11 assessment messages and expected outcomes/categories.
- Each scenario prints individual checks and an overall PASS/FAIL.
- Scenario 9 deliberately simulates a timeout after the mock ticket has committed. The app looks up the same idempotency key before retrying, so it recovers the existing ticket rather than creating a duplicate.
- The evaluator uses local retrieval and static approved KB answers; no API key is needed for evaluation.

### 2. Persistent storage

- `storage.py` creates SQLite tables for conversations, tickets, and audit events.
- The app persists only redacted messages. Passwords, OTPs, tokens, employee IDs and email addresses are masked before processing and before writing to SQLite.
- The assessment's existing open ticket `INC-1042` for `rahul.m` is seeded once.
- The application database survives Streamlit reruns and application restarts.

### 3. Human overrides

In **Dashboard & overrides**, a helpdesk lead can change:

- Category
- Priority (Low / Normal / High)
- Outcome (Answered / Ticket raised / Refused)

A non-empty reason and agent identifier are required. Each changed field creates an audit event containing the timestamp, actor, old value, new value, and reason. If an override changes the outcome to `Ticket raised` and no ticket exists, a mock ticket is created. If an existing ticket is changed to another outcome, it is not silently cancelled; that is explicitly recorded in the audit history.

### 4. Audit trail

The **Audit trail** tab shows ticket-creation and human-override events. The audit table is append-only through the application UI; it has no edit/delete operation. Human override reasons are passed through the same secret-redaction function before storage.

## Decision flow and trust boundaries

1. The logged-in employee is selected from the mock directory; identity is never accepted from the message text.
2. Code masks secrets before classification, embedding, LLM calls, or persistence.
3. `config.json` contains categories and keyword rules. Code owns classification, refusal, priority defaults, ticket creation, retrieval threshold, and category agreement.
4. Retrieval uses Weaviate Cloud/OpenAI embeddings when configured; local lexical retrieval is the safe fallback.
5. The LLM may phrase an answer only after an approved article passes the confidence and category gates. Citations are added by code. If the LLM is unavailable, the approved static KB answer is used.
6. Weak or mismatched retrieval, explicit ticket requests, live printer-status questions, and hardware damage do not rely on an LLM answer.
7. SQLite stores the redacted conversation and decision. Human changes are recorded as audit events.

## Configuration

- `OPENAI_API_KEY`: enables OpenAI answer generation and embeddings.
- `OPENAI_CHAT_MODEL`: defaults to `gpt-4o-mini`.
- `OPENAI_EMBEDDING_MODEL`: defaults to `text-embedding-3-small`.
- `WEAVIATE_URL` and `WEAVIATE_API_KEY`: enable Weaviate Cloud retrieval.
- `MIN_RETRIEVAL_CONFIDENCE`: defaults to `0.55`.
- `HELPDESK_DB_PATH`: optional SQLite path override (useful for isolated tests).

## LangChain

LangChain is intentionally not added. This assessment has one fixed retrieval-and-answer path; the direct OpenAI SDK keeps redaction, confidence checks, and fallback logic explicit and easy to inspect. A chain framework is not needed to meet L3.

## Known limitations

- The evaluator validates deterministic decisions and safety rules; it does not grade LLM wording or live cloud availability.
- Similarity scores are heuristics, not calibrated probabilities.
- Agent identity is a mock form field, not authenticated enterprise identity. A production system must use SSO/RBAC and restrict override access.
- The audit table is append-only in this demo UI but is not cryptographically tamper-proof or backed by an external immutable log service.
- Tickets are local mock records, not created in a real ticketing platform.
