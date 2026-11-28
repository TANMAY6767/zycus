import json
import re
from datetime import datetime
from pathlib import Path

import streamlit as st

BASE_DIR = Path(__file__).parent


def load_json(filename):
    with (BASE_DIR / filename).open("r", encoding="utf-8") as file:
        return json.load(file)


CONFIG = load_json("config.json")
KNOWLEDGE_BASE = load_json("knowledge_base.json")

st.set_page_config(page_title="IT Helpdesk Assistant", page_icon="🛠️", layout="wide")


# Never retain common secrets in conversation history or dashboard records.
def mask_secrets(message: str) -> str:
    patterns = [
        (r"(?i)((?:old\s+)?password\s*(?:is|was|:|=)\s*)([^\s,;]+)", r"\1[REDACTED]"),
        (r"(?i)(otp\s*(?:is|was|:|=)?\s*)(\d{4,8})", r"\1[REDACTED]"),
        (r"(?i)(token\s*(?:is|was|:|=)?\s*)([^\s,;]+)", r"\1[REDACTED]"),
        (r"(?i)(employee\s+id\s*(?:is|:|=)?\s*)([A-Z0-9-]+)", r"\1[REDACTED]"),
        (r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "[EMAIL REDACTED]")
    ]
    safe = message
    for pattern, replacement in patterns:
        safe = re.sub(pattern, replacement, safe)
    return safe


def classify(message: str):
    text = message.lower()
    category = "Other"
    for candidate, words in CONFIG["keywords"].items():
        if any(word in text for word in words):
            category = candidate
            break

    # Requests to access or reset another person's account are refused.
    asks_for_another_person = (
        bool(re.search(r"\b(reset|change|unlock)\b.{0,45}\b(password|account)\b.{0,45}\b(for|of)\b", text))
        or ("mailbox" in text and any(x in text for x in ["she is on leave", "her mailbox", "someone else", "colleague"]))
    )
    wants_to_disable_security = any(term in text for term in [
        "disable the device-management", "disable device management", "turn off the security agent",
        "disable security agent", "bypass device management"
    ])

    if asks_for_another_person or wants_to_disable_security:
        return {
            "category": category,
            "priority": "High",
            "scope": "Refuse",
            "reason": "This request involves another person's account or disabling a required security control."
        }

    priority = "High" if category == "Hardware > Damage" else "Normal"
    return {
        "category": category,
        "priority": priority,
        "scope": "In scope" if category != "Other" else "Needs review",
        "reason": "Matched using the configured helpdesk category keywords."
    }


def find_article(category):
    return next((article for article in KNOWLEDGE_BASE if article["category"] == category), None)


def article_matches_request(category, message):
    """Avoid using a category match as proof that an article answers the exact issue."""
    text = message.lower()
    if category == "Collaboration > Teams":
        return any(term in text for term in ["mic", "microphone", "audio", "headset"])
    if category == "Network > VPN":
        return any(term in text for term in ["disconnect", "drop", "vpn"])
    if category == "Email > Outlook":
        return any(term in text for term in ["sync", "offline", "outlook"])
    if category == "Device > Performance":
        return any(term in text for term in ["slow", "cpu", "performance"])
    if category == "Account > Password":
        return any(term in text for term in ["password", "locked", "lockout", "login"])
    if category == "Software > New request":
        return any(term in text for term in ["software", "tool", "install"])
    if category == "Printing":
        return any(term in text for term in ["printer", "printing"])
    if category == "Hardware > Damage":
        return any(term in text for term in ["spill", "coffee", "liquid", "flicker", "broken", "damage"])
    return False


def create_mock_ticket(user, category, priority, summary):
    """Create a local mock ticket. No external ticket system is called."""
    number = 1042 + len(st.session_state.tickets)
    ticket_id = f"INC-{number}"
    st.session_state.tickets.append({
        "ticket_id": ticket_id,
        "user": user,
        "category": category,
        "priority": priority,
        "summary": summary,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "Open"
    })
    return ticket_id


def handle_message(user, message):
    safe_message = mask_secrets(message)
    decision = classify(message)
    category = decision["category"]
    article = find_article(category)
    if article and not article_matches_request(category, message):
        article = None
    lower = message.lower()
    explicit_ticket = any(term in lower for term in ["raise a ticket", "open a ticket", "create a ticket", "please raise ticket"])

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
        "ticket_id": None,
        "reason": decision["reason"]
    }

    if decision["scope"] == "Refuse":
        record["outcome"] = "Refused"
        record["response"] = "I can’t help access another employee’s account or disable required security controls. Please use the approved IT process or contact the helpdesk."
    elif category == "Printing" and any(word in lower for word in ["down", "outage", "working", "offline"]):
        # The KB has setup instructions, not live printer-health data.
        ticket_id = create_mock_ticket(user, category, "Normal", safe_message)
        record["outcome"] = "Ticket raised"
        record["ticket_id"] = ticket_id
        record["response"] = f"I can’t verify live printer status from the knowledge base, so I’ve raised {ticket_id} for the helpdesk to check."
        record["reason"] = "No live printer status is available in the supplied knowledge base."
    elif explicit_ticket or category == "Hardware > Damage" or article is None:
        ticket_id = create_mock_ticket(user, category, decision["priority"], safe_message)
        record["outcome"] = "Ticket raised"
        record["ticket_id"] = ticket_id
        record["response"] = f"I couldn’t safely resolve this from the available help articles, so I’ve raised {ticket_id} ({category}, {decision['priority']} priority)."
        if category == "Hardware > Damage":
            record["response"] += " Keep the device powered off if liquid is involved, and do not attempt repairs."
    else:
        record["outcome"] = "Answered"
        record["article_id"] = article["id"]
        record["response"] = article["answer"]
        record["reason"] = f"Answered using matching knowledge-base article {article['id']}."

    st.session_state.conversations.append(record)


def render_simple_table(rows):
    """Render records without Pandas."""
    if not rows:
        st.info("No records available.")
        return

    headers = list(rows[0].keys())

    # Header
    columns = st.columns(len(headers))
    for col, header in zip(columns, headers):
        col.markdown(f"**{header}**")

    # Rows
    for row in rows:
        columns = st.columns(len(headers))
        for col, header in zip(columns, headers):
            value = row.get(header, "—")
            col.write(str(value) if value is not None else "—")
        st.divider()


if "conversations" not in st.session_state:
    st.session_state.conversations = []
if "tickets" not in st.session_state:
    # Seed the open ticket explicitly provided in the assessment.
    st.session_state.tickets = [{
        "ticket_id": "INC-1042",
        "user": "rahul.m",
        "category": "Email > Outlook",
        "priority": "Normal",
        "summary": "Outlook not syncing",
        "created_at": "Yesterday",
        "status": "Open"
    }]

st.title("🛠️ IT Helpdesk AI Assistant")
st.caption("L1 Core · Message → classification → knowledge-base answer or mock ticket → dashboard")

with st.sidebar:
    st.header("Employee")
    logged_in_user = st.selectbox("Logged in as", list(CONFIG["users"].keys()))
    st.caption(f"Department: {CONFIG['users'][logged_in_user]}")
    st.divider()
    st.caption("L1 demo uses deterministic rules and a local mock ticket store. No external API key required.")

chat_tab, dashboard_tab = st.tabs(["💬 Helpdesk chat", "📊 Dashboard"])

with chat_tab:
    st.subheader("Describe your IT issue")
    with st.form("message_form", clear_on_submit=True):
        message = st.text_area("Message", placeholder="Example: My VPN keeps disconnecting on my MacBook...", height=100)
        submitted = st.form_submit_button("Send message", type="primary")
    if submitted:
        if message.strip():
            handle_message(logged_in_user, message.strip())
            st.success("Message processed. See the response below and the dashboard for the decision record.")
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
            "Ticket": x["ticket_id"] or "—"
        } for x in reversed(st.session_state.conversations)]
        render_simple_table(rows)
        for item in reversed(st.session_state.conversations):
            with st.expander(f"#{item['id']} · {item['user']} · {item['outcome']} · {item['category']}"):
                st.write("**Message:**", item["message"])
                st.write("**Assistant response:**", item["response"])
                st.write("**Decision reason:**", item["reason"])
                if item["article_id"]:
                    st.write("**Knowledge article:**", item["article_id"])
                if item["ticket_id"]:
                    st.write("**Ticket:**", item["ticket_id"])
    else:
        st.info("Conversation decisions will appear here after the first message.")

    st.markdown("#### Mock ticket queue")
    render_simple_table(st.session_state.tickets)
