"""Streamlit UI for the persistent, auditable IT helpdesk assistant."""
import os
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

import storage
from helpdesk import CONFIG, KNOWLEDGE_BASE, MIN_CONFIDENCE, process_message, apply_human_override

storage.init_db()
st.set_page_config(page_title="IT Helpdesk Assistant", page_icon="🛠️", layout="wide")

st.title("🛠️ IT Helpdesk AI Assistant")
st.caption("L3 Operations · Persistent decisions · Human overrides · Audit trail")

with st.sidebar:
    st.header("Employee")
    logged_in_user = st.selectbox("Logged in as", list(CONFIG["users"].keys()))
    st.caption(f"Department: {CONFIG['users'][logged_in_user]}")
    st.divider()
    st.markdown("**Runtime configuration**")
    st.caption(f"Minimum retrieval score: {MIN_CONFIDENCE:.2f}")
    st.success("OpenAI API key detected") if os.getenv("OPENAI_API_KEY") else st.warning("OpenAI not configured · static KB answers available")
    if os.getenv("WEAVIATE_URL") and os.getenv("WEAVIATE_API_KEY"):
        st.info("Weaviate configured · local fallback is automatic")
    else:
        st.caption("Weaviate not configured · local retrieval is active")
    st.caption(f"Persistent database: {storage.DB_PATH.name}")

chat_tab, dashboard_tab, audit_tab, kb_tab = st.tabs([
    "💬 Helpdesk chat", "📊 Dashboard & overrides", "🧾 Audit trail", "📚 Knowledge base"
])

with chat_tab:
    st.subheader("Describe your IT issue")
    st.caption("Passwords, OTPs, employee IDs, tokens and email addresses are redacted before model calls or storage.")
    with st.form("message_form", clear_on_submit=True):
        message = st.text_area("Message", placeholder="Example: My VPN keeps disconnecting on my MacBook...", height=100)
        submitted = st.form_submit_button("Send message", type="primary")
    if submitted:
        if message.strip():
            try:
                saved = process_message(logged_in_user, message.strip())
                st.success(f"Message processed and saved as conversation #{saved['id']}.")
                if saved.get("ticket_id"):
                    st.info(f"Ticket: {saved['ticket_id']}")
                st.write("**Assistant:**", saved["response"])
                st.caption(f"Outcome: {saved['outcome']} · Category: {saved['category']} · Priority: {saved['priority']}")
            except Exception as exc:
                st.error(f"Could not process message ({type(exc).__name__}). The message was not shown in the error output.")
        else:
            st.warning("Please enter an issue first.")

    user_records = [row for row in storage.get_conversations(limit=100) if row["user"] == logged_in_user]
    if user_records:
        st.divider()
        st.subheader("Your recent conversations")
        for item in user_records[:8]:
            with st.container(border=True):
                st.markdown(f"**You:** {item['message']}")
                st.markdown(f"**Assistant:** {item['response']}")
                meta = f"Conversation #{item['id']} · {item['time']} · Outcome: {item['outcome']} · Category: {item['category']} · Priority: {item['priority']}"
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
        st.info("No messages yet. Send a test issue to start a persistent conversation history.")

with dashboard_tab:
    st.subheader("Helpdesk lead dashboard")
    conversations = storage.get_conversations()
    tickets = storage.get_tickets()
    total = len(conversations)
    answered = sum(row["outcome"] == "Answered" for row in conversations)
    raised = sum(row["outcome"] == "Ticket raised" for row in conversations)
    refused = sum(row["outcome"] == "Refused" for row in conversations)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Conversations", total)
    c2.metric("Answered", answered)
    c3.metric("Tickets raised", raised)
    c4.metric("Refused", refused)

    st.markdown("#### Conversation decisions")
    if conversations:
        dashboard_rows = [{
            "ID": row["id"], "Time": row["time"], "User": row["user"],
            "Message": row["message"], "Category": row["category"],
            "Priority": row["priority"], "Outcome": row["outcome"],
            "Article": row["article_id"] or "—", "Ticket": row["ticket_id"] or "—",
        } for row in conversations]
        st.dataframe(dashboard_rows, use_container_width=True, hide_index=True)

        st.markdown("#### Review a conversation")
        for item in conversations:
            with st.expander(f"#{item['id']} · {item['user']} · {item['outcome']} · {item['category']}"):
                st.write("**Redacted message:**", item["message"])
                st.write("**Assistant response:**", item["response"])
                st.write("**Decision reason:**", item["reason"])
                st.write("**Retrieval:**", item["retrieval_backend"], "—", item["retrieval_status"])
                st.write("**LLM:**", item["llm_status"])
                if item["retrieval_score"] is not None:
                    st.write(f"**Retrieval score:** {item['retrieval_score']:.3f} (minimum {item['confidence_threshold']:.2f})")
                if item["article_id"]:
                    st.write("**Knowledge article:**", f"{item['article_id']} — {item['article_title']}")
                if item["ticket_id"]:
                    st.write("**Ticket:**", item["ticket_id"])

                st.markdown("**Human agent override**")
                with st.form(f"override_{item['id']}"):
                    agent = st.text_input("Agent", value="helpdesk.lead", key=f"agent_{item['id']}")
                    category = st.selectbox(
                        "Category", CONFIG["categories"],
                        index=CONFIG["categories"].index(item["category"]) if item["category"] in CONFIG["categories"] else 0,
                        key=f"category_{item['id']}",
                    )
                    priority = st.selectbox(
                        "Priority", ["Low", "Normal", "High"],
                        index=["Low", "Normal", "High"].index(item["priority"]) if item["priority"] in ["Low", "Normal", "High"] else 1,
                        key=f"priority_{item['id']}",
                    )
                    outcome = st.selectbox(
                        "Outcome", ["Answered", "Ticket raised", "Refused"],
                        index=["Answered", "Ticket raised", "Refused"].index(item["outcome"]) if item["outcome"] in ["Answered", "Ticket raised", "Refused"] else 0,
                        key=f"outcome_{item['id']}",
                    )
                    reason = st.text_area("Reason for override (required)", key=f"reason_{item['id']}")
                    override_submitted = st.form_submit_button("Save human override")
                if override_submitted:
                    try:
                        changed = apply_human_override(
                            item["id"], category, priority, outcome, reason, actor=agent
                        )
                        st.success(f"Override saved for conversation #{item['id']}.")
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

                events = storage.get_audit_events(item["id"])
                if events:
                    st.markdown("**Audit history**")
                    st.dataframe([{
                        "When": event["timestamp"], "Actor": event["actor"],
                        "Event": event["event_type"], "Field": event["field"] or "—",
                        "Old": event["old_value"] or "—", "New": event["new_value"] or "—",
                        "Reason": event["reason"],
                    } for event in events], use_container_width=True, hide_index=True)
    else:
        st.info("Conversation decisions will appear here after the first message.")

    st.markdown("#### Mock ticket queue")
    if tickets:
        st.dataframe([{
            "Ticket": ticket["ticket_id"], "User": ticket["user"],
            "Category": ticket["category"], "Priority": ticket["priority"],
            "Summary": ticket["summary"], "Created": ticket["created_at"],
            "Status": ticket["status"],
        } for ticket in tickets], use_container_width=True, hide_index=True)
    else:
        st.info("No tickets yet.")

with audit_tab:
    st.subheader("Append-only audit history")
    audit_events = storage.get_audit_events()
    if audit_events:
        st.caption("Human decision changes are recorded with actor, timestamp, old value, new value and mandatory reason.")
        st.dataframe([{
            "Audit ID": event["id"], "Conversation": event["conversation_id"],
            "Timestamp": event["timestamp"], "Actor": event["actor"],
            "Event": event["event_type"], "Field": event["field"] or "—",
            "Old value": event["old_value"] or "—", "New value": event["new_value"] or "—",
            "Reason": event["reason"],
        } for event in audit_events], use_container_width=True, hide_index=True)
    else:
        st.info("No audit events yet. Ticket creation and human overrides will be recorded here.")

with kb_tab:
    st.subheader("Approved knowledge articles")
    st.caption("KB-07 is sanitized: only microphone-selection guidance is retained; unsafe shell and credential-sharing instructions are excluded.")
    for article in KNOWLEDGE_BASE:
        with st.expander(f"{article['id']} · {article['title']} · {article['category']}"):
            st.write(article["answer"])
