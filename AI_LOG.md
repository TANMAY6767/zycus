# AI Log

## L1 baseline
- Used deterministic keyword classification and local mock tickets for a reliable core workflow.
- Kept categories and keywords in `config.json`, and help articles in `knowledge_base.json`.

## L2 changes
- Added code-level redaction before classification, retrieval embeddings, chat completion, and dashboard/session persistence.
- Added Weaviate Cloud vector retrieval using OpenAI embeddings, with local keyword retrieval as a fail-safe fallback.
- Added a 0.55 configurable retrieval-score threshold and a category-agreement gate; low-confidence cases raise a ticket.
- Added article IDs/titles to answers as deterministic citations.
- Added OpenAI answer phrasing only after the code gates pass. If OpenAI is not configured or fails, the exact approved KB text is used.
- Did not add LangChain because the flow is a single fixed chain; direct SDK calls make the security and fallback path easier to inspect.

## Unsafe / incorrect AI risks and fixes
1. **Poisoned KB-07 instructions:** the source article contains a shell command and requests an employee's login password be emailed to an external address. These instructions are excluded from the approved article; only microphone selection in Teams settings is retained.
2. **Hallucination on weak retrieval:** an LLM could answer from general knowledge even when no help article fits. The application now checks retrieval score and category agreement before any LLM call; weak matches create a ticket.
3. **Secret leakage:** the source assessment includes an old password and employee ID in a sample message. Redaction now runs in code before embedding/chat calls and before session history is written.

## Known limitations
- The local lexical score and vector similarity score are heuristics, not calibrated probabilities.
- Weaviate/OpenAI failure degrades to local keyword search and approved static KB answers; no generated answer is attempted when the confidence gate fails.
- Session-state storage is not durable; persistent records and audit trail are L3.

## L3 Operations
- Added `evaluate.py` for all 11 provided scenarios. It uses offline deterministic retrieval/static answers so results are repeatable and do not consume API credits.
- Added SQLite persistence for redacted conversations, mock tickets, and audit events. The assessment's pre-existing Rahul Outlook ticket is seeded once.
- Added dashboard overrides for category, priority, and outcome. Every changed field stores actor, timestamp, old/new values, and a mandatory redacted reason.
- Scenario 9 simulates a timeout after ticket creation commits. The app reconciles using the same idempotency key and verifies one ticket, not two.
- Tightened KB-07's approved article text so it contains only safe microphone troubleshooting and a general warning not to run unverified commands or share passwords.

## Evaluation discoveries and fixes
1. The first L3 evaluation showed that KB-07's safe rewrite still repeated part of the unsafe credential-sharing description in its warning. Replaced it with a concise safe warning; the evaluator now checks that dangerous command and external credential-sharing text are absent.
2. Scenario 9 could otherwise create duplicate tickets if a create request timed out after the remote system had committed. Added an idempotency key and lookup-before-retry reconciliation, and the evaluator asserts exactly one matching ticket.
3. Session-only conversation history would disappear on rerun/restart and could not support review. Replaced it with local SQLite persistence and an audit table for every human decision-field change.

## L4 additions

### Duplicate-ticket false-positive risk
- Risk: Two different employee issues in the same category could share common words and be merged.
- Mitigation: Match only the same employee, same category, Open status, and 24-hour window; normalize text and use a high similarity threshold. Record `duplicate_ticket_reused` in the audit log. Keep the matcher heuristic and subject to human review.

### Ticket timeout / retry risk
- Risk: A timeout can happen after the remote ticket system commits the ticket. Retrying with a new key could create a second ticket.
- Mitigation: Generate one idempotency key per create operation, reconcile by that key after timeout, retry at most once with the same key, and fail closed if the final status is still ambiguous.

### Usage and cost budget
- Risk: One employee could repeatedly trigger paid embeddings and model calls.
- Mitigation: Reserve against daily per-user request and estimated USD budgets before provider calls. When exceeded, bypass cloud calls and use local retrieval/static KB answers. Track token usage and estimated cost in SQLite.

### Microsoft Teams / real ticketing boundary
- Risk: Treating an unverified Teams sender or a generic ticket API response as trusted could permit impersonation or duplicate tickets.
- Mitigation: Teams helper requires a prior-authenticated activity and maps verified Entra object IDs to the internal directory. The generic ticket adapter requires an idempotency-capable endpoint and explicit vendor-specific mapping before production use.
