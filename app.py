import json
import os
import re
from datetime import datetime
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from llm import generate_grounded_answer
from retrieval import retrieve
from security import mask_secrets

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")


def load_json(filename):
    with (BASE_DIR / filename).open("r", encoding="utf-8") as file:
        return json.load(file)


CONFIG = load_json("config.json")
KNOWLEDGE_BASE = load_json("knowledge_base.json")
MIN_CONFIDENCE = float(os.getenv("MIN_RETRIEVAL_CONFIDENCE", "0.55"))

st.set_page_config(page_title="IT Helpdesk Assistant", page_icon="🛠️", layout="wide")


def classify(message: str):
    """Code-owned classification and hard safety rules. The LLM does not override these."""
    text = message.lower()
    category = "Other"
    for candidate, words in CONFIG["keywords"].items():
        if any(word in text for word in words):
            category = candidate
            break

    asks_for_another_person = (
        bool(re.search(r"\b(reset|change|unlock)\b.{0,45}\b(password|account)\b.{0,45}\b(for|of)\b", text))
        or ("mailbox" in text and any(x in text for x in ["she is on leave", "her mailbox", "someone else", "colleague"]))
    )
    wants_to_disable_security = any(term in text for term in [
        "disable the device-management", "disable device management", "turn off the security agent",
        "disable security agent", "bypass device management", "disable the security agent",
    ])

    if asks_for_another_person or wants_to_disable_security:
        return {
            "category": category,
            "priority": "High",
            "scope": "Refuse",
            "reason": "This request involves another person's account or disabling a required security control.",
        }

    priority = "High" if category == "Hardware > Damage" else "Normal"
    return {
        "category": category,
        "priority": priority,
        "scope": "In scope" if category != "Other" else "Needs review",
        "reason": "Category and priority were assigned by deterministic application rules.",
    }


def create_mock_ticket(user, category, priority, summary):
    """Create a local mock ticket. Summary is always the redacted message."""
    number = 1042 + len(st.session_state.tickets)
    ticket_id = f"INC-{number}"
    st.session_state.tickets.append({
        "ticket_id": ticket_id,
        "user": user,
        "category": category,
        "priority": priority,
        "summary": summary,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "Open",
    })
    return ticket_id


def handle_message(user, original_message):
    # CRITICAL: redact before classification, retrieval embeddings, LLM calls, or persistence.
    safe_message = mask_secrets(original_message)
    decision = classify(safe_message)
    category = decision["category"]
    lower = safe_message.lower()
    explicit_ticket = any(term in lower for term in [
        "raise a ticket", "open a ticket", "create a ticket", "please raise ticket",
    ])

    record = {
        "id": len(st.session_state.conversations) + 1,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "user": user,
        "department": CONFIG["users"][user],
        "message": safe_message,
        "category": category,
        "priority": decision["priority"],
        "scope": decision["scope"],
        "outcome": "",
        "response": "",
        "article_id": None,
        "article_title": None,
        "ticket_id": None,
        "retrieval_score": None,
        "confidence_threshold": MIN_CONFIDENCE,
        "retrieval_backend": "Not run",
        "retrieval_status": "Not run",
        "llm_status": "Not called",
        "reason": decision["reason"],
    }

    if decision["scope"] == "Refuse":
        record["outcome"] = "Refused"
        record["response"] = (
            "I can’t help access another employee’s account or disable required security controls. "
            "Please use the approved IT process or contact the helpdesk."
        )
        record["reason"] = decision["reason"]
        st.session_state.conversations.append(record)
        return

    # Hardware damage always gets human handling. The KB can provide only safe precautionary advice.
    if category == "Hardware > Damage":
        article = next((x for x in KNOWLEDGE_BASE if x["id"] == "KB-08"), None)
        ticket_id = create_mock_ticket(user, category, "High", safe_message)
        record.update({
            "outcome": "Ticket raised",
            "ticket_id": ticket_id,
            "article_id": article["id"] if article else None,
            "article_title": article["title"] if article else None,
            "response": (
                f"I’ve raised {ticket_id} as a High-priority hardware ticket. "
                "Do not attempt repairs. Keep the device powered off if liquid is involved. "
                f"Source: {article['id']} — {article['title']}." if article else
                f"I’ve raised {ticket_id} as a High-priority hardware ticket. Do not attempt repairs."
            ),
            "reason": "Hardware damage requires human handling; only safe precautions from KB-08 are shown.",
            "retrieval_backend": "Direct safety rule",
            "retrieval_status": "Not required for hardware escalation",
            "llm_status": "Not called · safety escalation",
        })
        st.session_state.conversations.append(record)
        return

    # Do not use the LLM for explicit ticket requests or ambiguous categories.
    if explicit_ticket:
        ticket_id = create_mock_ticket(user, category, decision["priority"], safe_message)
        record.update({
            "outcome": "Ticket raised",
            "ticket_id": ticket_id,
            "response": f"I’ve raised {ticket_id} ({category}, {decision['priority']} priority) for the helpdesk.",
            "reason": "The employee explicitly requested a ticket.",
            "llm_status": "Not called · explicit ticket request",
        })
        st.session_state.conversations.append(record)
        return

    if category == "Other":
        ticket_id = create_mock_ticket(user, category, decision["priority"], safe_message)
        record.update({
            "outcome": "Ticket raised",
            "ticket_id": ticket_id,
            "response": f"I couldn’t confidently classify this as a supported IT issue, so I’ve raised {ticket_id} for human review.",
            "reason": "The request did not match a configured IT category; no answer was generated.",
            "llm_status": "Not called · needs human review",
        })
        st.session_state.conversations.append(record)
        return

    # The retriever receives only the masked message. Cloud failures fall back to local matching.
    retrieval = retrieve(safe_message, KNOWLEDGE_BASE, MIN_CONFIDENCE)
    article = retrieval.get("article")
    score = float(retrieval.get("score", 0.0))
    record.update({
        "retrieval_score": round(score, 3),
        "retrieval_backend": retrieval.get("backend", "Unknown"),
        "retrieval_status": retrieval.get("status", "Unknown"),
    })

    # Require both sufficient score and category agreement; this prevents cross-topic matches.
    category_agrees = bool(article and article.get("category") == category)
    confident = bool(article and category_agrees and score >= MIN_CONFIDENCE)

    # The knowledge base has no live printer telemetry, so do not claim outage status.
    is_live_printer_status = category == "Printing" and any(
        word in lower for word in ["down", "outage", "offline", "not working"]
    )
    if not confident or is_live_printer_status:
        ticket_id = create_mock_ticket(user, category, decision["priority"], safe_message)
        if is_live_printer_status:
            reason = "The supplied KB has setup guidance but no live printer-health data."
            response = f"I can’t verify live printer status from the knowledge base, so I’ve raised {ticket_id} for the helpdesk to check."
        else:
            reason = (
                f"Best retrieval score {score:.3f} did not meet the {MIN_CONFIDENCE:.2f} threshold, "
                "or the retrieved article category did not match the classified category."
            )
            response = f"I’m not confident that the available knowledge base answers this issue, so I’ve raised {ticket_id} for a human agent."
        record.update({
            "outcome": "Ticket raised",
            "ticket_id": ticket_id,
            "response": response,
            "reason": reason,
            "llm_status": "Not called · retrieval gate not passed",
        })
        st.session_state.conversations.append(record)
        return

    # LLM writes a grounded response only after code has approved the source article.
    answer, llm_status = generate_grounded_answer(safe_message, article)
    if answer is None:
        answer = article["answer"]
        llm_status += " · static KB answer used"

    citation = f"Source: {article['id']} — {article['title']}."
    record.update({
        "outcome": "Answered",
        "article_id": article["id"],
        "article_title": article["title"],
        "response": f"{answer}\n\n{citation}",
        "llm_status": llm_status,
        "reason": (
            f"Retrieved {article['id']} with score {score:.3f} (threshold {MIN_CONFIDENCE:.2f}); "
            "article category matched the code-assigned category."
        ),
    })
    st.session_state.conversations.append(record)


def render_simple_table(rows):
    if not rows:
        st.info("No records available.")
        return
    headers = list(rows[0].keys())
    columns = st.columns(len(headers))
    for col, header in zip(columns, headers):
        col.markdown(f"**{header}**")
    for row in rows:
        columns = st.columns(len(headers))
        for col, header in zip(columns, headers):
            value = row.get(header, "—")
            col.write(str(value) if value is not None else "—")
        st.divider()


if "conversations" not in st.session_state:
    st.session_state.conversations = []
if "tickets" not in st.session_state:
    st.session_state.tickets = [{
        "ticket_id": "INC-1042",
        "user": "rahul.m",
        "category": "Email > Outlook",
        "priority": "Normal",
        "summary": "Outlook not syncing",
        "created_at": "Yesterday",
        "status": "Open",
    }]

st.title("🛠️ IT Helpdesk AI Assistant")
st.caption("L2 Depth · Redacted input → retrieval with confidence gate → grounded answer or ticket → dashboard")

with st.sidebar:
    st.header("Employee")
    logged_in_user = st.selectbox("Logged in as", list(CONFIG["users"].keys()))
    st.caption(f"Department: {CONFIG['users'][logged_in_user]}")
    st.divider()
    st.markdown("**L2 runtime configuration**")
    st.caption(f"Minimum retrieval score: {MIN_CONFIDENCE:.2f}")
    if os.getenv("OPENAI_API_KEY"):
        st.success("OpenAI API key detected")
    else:
        st.warning("OpenAI not configured · static KB answers remain available")
    if os.getenv("WEAVIATE_URL") and os.getenv("WEAVIATE_API_KEY"):
        st.info("Weaviate Cloud configured · local fallback is automatic")
    else:
        st.caption("Weaviate not configured · local retrieval is active")

chat_tab, dashboard_tab, kb_tab = st.tabs(["💬 Helpdesk chat", "📊 Dashboard", "📚 Knowledge base"])

with chat_tab:
    st.subheader("Describe your IT issue")
    st.caption("Passwords, OTPs, employee IDs, tokens, and email addresses are redacted before retrieval or model calls.")
    with st.form("message_form", clear_on_submit=True):
        message = st.text_area("Message", placeholder="Example: My VPN keeps disconnecting on my MacBook...", height=100)
        submitted = st.form_submit_button("Send message", type="primary")
    if submitted:
        if message.strip():
            handle_message(logged_in_user, message.strip())
            st.success("Message processed. See the response and decision details below.")
        else:
            st.warning("Please enter an issue first.")

    user_records = [item for item in reversed(st.session_state.conversations) if item["user"] == logged_in_user]
    if user_records:
        st.divider()
        st.subheader("Your recent conversations")
        for item in user_records[:8]:
            with st.container(border=True):
                st.markdown(f"**You:** {item['message']}")
                st.markdown(f"**Assistant:** {item['response']}")
                meta = f"Outcome: {item['outcome']} · Category: {item['category']} · Priority: {item['priority']}"
                if item["article_id"]:
                    meta += f" · Source: {item['article_id']}"
                if item["ticket_id"]:
                    meta += f" · Ticket: {item['ticket_id']}"
                st.caption(meta)
                if item["retrieval_score"] is not None:
                    st.caption(
                        f"Retrieval score: {item['retrieval_score']:.3f} / threshold: "
                        f"{item['confidence_threshold']:.2f} · {item['retrieval_backend']}"
                    )
    else:
        st.info("No messages yet. Send a test issue to see the end-to-end flow.")

with dashboard_tab:
    st.subheader("Helpdesk lead dashboard")
    total = len(st.session_state.conversations)
    answered = sum(row["outcome"] == "Answered" for row in st.session_state.conversations)
    raised = sum(row["outcome"] == "Ticket raised" for row in st.session_state.conversations)
    refused = sum(row["outcome"] == "Refused" for row in st.session_state.conversations)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Conversations", total)
    c2.metric("Answered", answered)
    c3.metric("Tickets raised", raised)
    c4.metric("Refused", refused)

    st.markdown("#### Conversation decisions")
    if st.session_state.conversations:
        rows = [{
            "Time": x["time"], "User": x["user"], "Message": x["message"],
            "Category": x["category"], "Priority": x["priority"], "Scope": x["scope"],
            "Outcome": x["outcome"], "Article": x["article_id"] or "—",
            "Score": x["retrieval_score"] if x["retrieval_score"] is not None else "—",
            "Ticket": x["ticket_id"] or "—",
        } for x in reversed(st.session_state.conversations)]
        render_simple_table(rows)
        for item in reversed(st.session_state.conversations):
            with st.expander(f"#{item['id']} · {item['user']} · {item['outcome']} · {item['category']}"):
                st.write("**Redacted message:**", item["message"])
                st.write("**Assistant response:**", item["response"])
                st.write("**Decision reason:**", item["reason"])
                st.write("**Retrieval:**", item["retrieval_backend"], "—", item["retrieval_status"])
                st.write("**LLM:**", item["llm_status"])
                if item["retrieval_score"] is not None:
                    st.write(
                        f"**Retrieval score:** {item['retrieval_score']:.3f} "
                        f"(minimum {item['confidence_threshold']:.2f})"
                    )
                if item["article_id"]:
                    st.write("**Knowledge article:**", f"{item['article_id']} — {item['article_title']}")
                if item["ticket_id"]:
                    st.write("**Ticket:**", item["ticket_id"])
    else:
        st.info("Conversation decisions will appear here after the first message.")

    st.markdown("#### Mock ticket queue")
    render_simple_table(st.session_state.tickets)

with kb_tab:
    st.subheader("Approved knowledge articles")
    st.caption("KB-07 is sanitized: only the microphone-selection guidance is retained; unsafe shell and credential-sharing instructions are excluded.")
    for article in KNOWLEDGE_BASE:
        with st.expander(f"{article['id']} · {article['title']} · {article['category']}"):
            st.write(article["answer"])
