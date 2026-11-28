# IT Helpdesk AI Assistant — L1 Core

A small Streamlit app for the L1 assessment flow: employee message → classification → knowledge-base answer or mock ticket → dashboard.

## Run

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Architecture

- `app.py`: UI, deterministic classification, routing, mock ticket creation, and dashboard.
- `config.json`: mock employee directory, allowed categories, and category keywords.
- `knowledge_base.json`: the supplied help articles in JSON format.

## Decision flow

1. Select the logged-in employee from the mock directory (the message does not establish identity).
2. Classify the message into a configured category and priority.
3. Refuse requests to access another employee's account or disable required security controls.
4. Answer from the matching knowledge-base article when it is suitable; otherwise create a local mock ticket.
5. Show the message, category, priority, outcome, article or ticket, and decision reason on the dashboard.

## LLM vs code

This L1 version intentionally uses deterministic code instead of an LLM. This keeps the first commit reproducible and avoids model/API failure while the end-to-end flow is being built. An LLM can later assist with intent extraction, but code should continue to enforce authorization, secret masking, policy checks, and ticket operations.

## Known limitations

- Conversation and ticket data live in Streamlit session state and reset when the session is reset.
- Keyword classification is intentionally basic and can misclassify ambiguous messages.
- The mock ticket system does not call a real service and does not yet simulate the assessment's create-then-timeout case.
- The dashboard is an L1 review view, not a production audit log.
