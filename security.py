"""Code-level protection for secrets before storage, retrieval, or model calls."""
import re


SECRET_PATTERNS = [
    # Named credentials (allow spaces in the value only when quoted; common cases are covered).
    (re.compile(r"(?i)((?:old\s+|new\s+)?password\s*(?:is|was|:|=)\s*)([^\s,;]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(\b(?:my|old|new)\s+password\s+)(?!is\b|was\b|for\b|reset\b)([^\s,;]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:one[- ]time\s+)?otp\s*(?:is|was|:|=)?\s*)(\d{4,8})"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:api[_ -]?key|client[_ -]?secret|access[_ -]?token|refresh[_ -]?token|secret|token)\s*(?:is|was|:|=)\s*)([^\s,;]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[A-Za-z0-9._~+/=-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{12,}"), r"\1[REDACTED]"),
    # OpenAI-style / GitHub-style keys and JWTs.
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "[SECRET REDACTED]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[SECRET REDACTED]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[SECRET REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[JWT REDACTED]"),
    # Personal identifiers / contact details should not be sent to a model unnecessarily.
    (re.compile(r"(?i)((?:employee\s+id|emp\s+id)\s*(?:is|:|=)?\s*)([A-Z0-9-]+)"), r"\1[REDACTED]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[EMAIL REDACTED]"),
]


def mask_secrets(message: str) -> str:
    """Return a safe copy. Call this before classification, embedding, LLM calls, or logging."""
    safe = str(message or "")
    for pattern, replacement in SECRET_PATTERNS:
        safe = pattern.sub(replacement, safe)
    return safe
