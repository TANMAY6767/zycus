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
