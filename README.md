# IT Helpdesk AI Assistant

A local Streamlit application that helps employees resolve common IT issues using an approved knowledge base. It classifies requests, retrieves relevant articles, returns cited answers when confidence is sufficient, and escalates uncertain or sensitive cases for human support.

The project implements all four levels (L1–L4) of the AI Engineering hands-on assessment, with deterministic business rules around optional AI components.

## Application Screenshots

### Screenshot 1
![Application Screenshot 1](screenshots/image%20%281%29.png)

### Screenshot 2
![Application Screenshot 2](screenshots/image%20%282%29.png)

### Screenshot 3
![Application Screenshot 3](screenshots/image%20%283%29.png)

### Screenshot 4
![Application Screenshot 4](screenshots/image.png)

## What the Project Does

- Lets employees describe IT issues through a helpdesk chat interface.
- Classifies issues using configurable categories and keyword rules.
- Retrieves relevant articles from the approved knowledge base.
- Generates grounded answers with article citations.
- Raises tickets when confidence is insufficient or human intervention is required.
- Redacts sensitive information before retrieval, model calls and conversation storage.
- Provides a dashboard for reviewing conversations and tickets.
- Supports human overrides with mandatory reasons and an audit trail.
- Tracks AI usage, estimated costs, sentiment and deflection analytics.
- Supports optional OpenAI and Weaviate integrations.

## Assignment Levels Implemented

### L1 — Core Helpdesk Workflow

The application accepts employee messages, classifies them into IT categories, retrieves relevant knowledge articles and answers common questions.

When an issue requires human intervention, the application creates a mock support ticket.

Categories and demo employee records are stored in `config.json`, while approved articles are stored in `knowledge_base.json`.

### L2 — Retrieval and Safe AI Responses

`security.py` masks sensitive values before retrieval, model calls and storage.

`retrieval.py` supports local lexical search and optional Weaviate Cloud vector search using OpenAI embeddings.

The application checks retrieval confidence and article/category agreement before answering.

If OpenAI is configured, `llm.py` generates an answer using the selected approved article. Citations are included in the response.

When external services are unavailable, the application falls back to local retrieval and approved static knowledge-base answers.

Low-confidence requests are escalated instead of answered through guessing.

### L3 — Evaluation, Persistence and Human Review

`storage.py` stores conversations, tickets, usage records and audit events in SQLite.

The dashboard allows a helpdesk reviewer to override:

- Category
- Priority
- Outcome

Every override requires a reason and is recorded in the audit trail.

`evaluate.py` runs all 11 assessment scenarios in deterministic offline mode.

Automated tests cover retrieval, security, persistence, human overrides and operational behaviour.

### L4 — Operational Safeguards and Analytics

The application includes:

- Duplicate-ticket detection.
- Safe ticket timeout recovery using idempotency keys.
- Per-user daily AI request limits.
- Per-user estimated AI cost limits.
- Deflection reporting.
- Sentiment reporting.
- Token usage and estimated cost tracking.

`teams_adapter.py` and the generic HTTP ticket adapter provide integration boundaries for Microsoft Teams and external ticketing systems.

Actual Teams bot deployment and vendor-specific ticketing integration require additional infrastructure and configuration.

## Technology Stack

| Technology | Purpose |
|---|---|
| Python | Backend and business logic |
| Streamlit | Interactive web application |
| OpenAI API | Embeddings and grounded response generation |
| Weaviate Cloud | Vector database and semantic retrieval |
| SQLite | Persistent conversations, tickets and audit records |
| Pandas | Dashboard data presentation |
| python-dotenv | Environment variable management |
| unittest | Automated testing |

## Architecture

```text
Employee
   |
   v
Streamlit Chat Interface
   |
   v
Security and Secret Redaction
   |
   v
Classification and Decision Engine
   |
   v
Knowledge Retrieval
   |
   +----------------------+
   |                      |
   v                      v
Weaviate Cloud       Local Retrieval
   |                      |
   +----------+-----------+
              |
              v
      Confidence Threshold
              |
       +------+------+
       |             |
       v             v
  Grounded Answer   Mock Ticket
       |             |
       +------+------+
              |
              v
       SQLite Storage
              |
       +------+------+
       |      |      |
       v      v      v
   Dashboard Audit Analytics
```

## Requirements

- Windows with PowerShell.
- Python 3.10 or later.
- Internet access for package installation.
- OpenAI API key (optional).
- Weaviate Cloud URL and API key (optional).

The application can also run without cloud credentials using local retrieval and static knowledge-base answers.

## Setup and Installation

Open PowerShell in the project directory.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` to configure optional cloud integrations:

```env
OPENAI_API_KEY=your_openai_api_key

WEAVIATE_URL=your_weaviate_cluster_url
WEAVIATE_API_KEY=your_weaviate_api_key

MIN_RETRIEVAL_CONFIDENCE=0.55

HELPDESK_DAILY_AI_REQUEST_LIMIT=30
HELPDESK_DAILY_AI_BUDGET_USD=0.25

TICKETING_MODE=mock
```

Keep `.env` private. It is excluded from Git.

## Run the Application

```powershell
streamlit run app.py
```

Open the local URL printed in your terminal, usually:

`http://localhost:8501`

Select a demo employee in the sidebar and submit an IT issue.

Use the dashboard tabs to review conversations, tickets, human overrides, audit history, knowledge articles and L4 analytics.

The first run creates `helpdesk.db` in the project directory.

## Run Evaluation and Automated Tests

The evaluator runs all 11 assessment scenarios in deterministic offline mode. It does not require OpenAI or Weaviate credentials.

Run the evaluation:

```powershell
python evaluate.py
```

Run all automated tests:

```powershell
python -m unittest test_l2.py test_l3.py test_l4.py -v
```

The evaluation generates `evaluation_results.txt`.

The implemented test suite covers:

- Knowledge retrieval and secret redaction.
- Prompt injection resistance.
- Conversation persistence.
- Human overrides and audit logging.
- Duplicate-ticket detection.
- Ticket timeout recovery.
- Per-user usage and cost limits.
- Sentiment and deflection reporting.
- Database migration.

## Project Structure

| File | Purpose |
|---|---|
| `app.py` | Streamlit UI, dashboard, analytics and audit trail |
| `helpdesk.py` | Classification, decision flow and ticket handling |
| `config.json` | Demo employees, categories and classification rules |
| `knowledge_base.json` | Approved IT knowledge articles |
| `security.py` | Secret and personal-data redaction |
| `retrieval.py` | Local and Weaviate retrieval |
| `llm.py` | OpenAI response generation |
| `storage.py` | SQLite persistence and audit records |
| `ticketing.py` | Mock and generic HTTP ticket adapters |
| `teams_adapter.py` | Microsoft Teams integration helper |
| `evaluate.py` | Offline assessment evaluator |
| `test_l2.py` | L2 automated tests |
| `test_l3.py` | L3 automated tests |
| `test_l4.py` | L4 automated tests |
| `AI_LOG.md` | AI prompts, mistakes and corrections |
| `screenshots/` | Application screenshots |

## Evaluation Results

The project has been tested against all 11 assessment scenarios.

**Latest local verification:**

- 11/11 assessment scenarios passed.
- 14/14 automated unit tests passed.
- SQLite persistence and database migration verified.
- Duplicate-ticket detection verified.
- Ticket timeout recovery verified.
- AI request and cost limits verified.

Run the evaluation and unit tests locally to reproduce these results.

## Scope and Limitations

- The employee selector and reviewer identity are demo controls, not company SSO or full role-based access control.
- SQLite is intended for local demonstration rather than concurrent production workloads.
- The generic HTTP ticket adapter requires a compatible API supporting idempotency.
- Microsoft Teams integration requires bot registration, tenant configuration and authenticated webhook deployment.
- Duplicate matching, local retrieval scoring and sentiment analysis use heuristics.
- AI cost calculations are estimates and not actual billing records.
- Real production deployment requires additional monitoring, authentication, access control and infrastructure hardening.

## Security

- API credentials are loaded from environment variables.
- Sensitive values are masked before model calls and conversation storage.
- Knowledge-base content is treated as untrusted data.
- Answers are grounded in approved knowledge articles.
- Low-confidence questions are escalated rather than answered speculatively.
- Ticket creation uses idempotency and duplicate detection.

**Built as an end-to-end AI Engineering assessment project, demonstrating retrieval-augmented generation, LLM integration, vector search, application security, operational evaluation and human-in-the-loop workflows.**