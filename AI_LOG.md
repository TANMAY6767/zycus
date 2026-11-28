# AI Log

## Initial design choices

- Used deterministic keyword classification for the first commit so the core workflow works without an API key.
- Kept categories and keyword rules in `config.json`, and help articles in `knowledge_base.json`.
- Seeded the supplied open ticket `INC-1042` for `rahul.m`.
- Excluded the unsafe command and external password-sharing instruction embedded in KB-07; retained only the safe microphone-selection guidance.
- Redacted obvious password, OTP, token, and email values before storing messages in session history.

## Known limitations to revisit

1. Keyword matching can be over-confident when one message contains multiple intents. Improve with explicit multi-intent handling and tests.
2. The current secret redaction patterns are basic and may miss secrets in unusual formats. Expand tests and redact before any future model call.
