# Northstar Customer Complaint Root-Cause Agent

An agent that investigates customer complaints for Northstar Commerce. Given a
complaint and an account ID, it looks up the customer's setup, searches past
support tickets, known defects, product docs and release notes, and returns
one of five outcomes with cited evidence:

| Status | Meaning |
|---|---|
| `diagnosed` | An applicable known defect explains the complaint |
| `fix_recommended` | The customer's own settings or usage cause it, and they can fix it |
| `clarification_required` | Missing details could change the answer, so it asks up to 3 questions |
| `escalated` | A human needs to look at it |
| `abstained` | Not enough reliable evidence to say anything |

## How it works

See `architecture/architecture.mmd` for the diagram.

1. **Planner** (`app/agents/nodes.py`). Picks the next step. Fixed rules run
   before the LLM is asked anything:
   - no account ID: ask for it
   - account lookup failed: abstain
   - a search failed: abstain
   - tool-call or iteration limit reached: abstain
2. **Tools** (`app/tools/`). Customer lookup reads `data/customers.json`.
   The three search tools query Pinecone, each filtered to its own
   `document_type`.
3. **Applicability filter** (`app/retrieval/filters.py`). A search result only
   counts if it matches the customer's region, environment, product version
   and feature flags. This stops a US-only defect from being blamed for a UK
   complaint just because the text is similar.
4. **Diagnosis**. The LLM writes a JSON diagnosis from the collected evidence.
   Citations that weren't actually retrieved are removed afterwards.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # then fill in your keys
```

The Pinecone index must be a document index with integrated embedding on the
`chunk_text` field, because search uses `EmbedQuery(field="chunk_text")`.

Load the evidence into Pinecone (only needed once, or after changing `data/`):

```powershell
python -m app.retrieval.ingestion
```

## Running

```powershell
# API
uvicorn app.main:app --reload

# Frontend, in a second terminal
streamlit run frontend/streamlit_app.py
```

Example request:

```powershell
curl -X POST http://localhost:8000/investigate `
  -H "Content-Type: application/json" `
  -d '{"complaint": "Checkout fails whenever we combine a gift card with a discount code.", "account_id": "ACCT-006"}'
```

`account_id` is optional. Without it the agent asks for details instead of
guessing.

## Tests

```powershell
pytest            # unit tests, no network or API keys needed
pytest -m live -v # the 9 cases in data/evaluation_cases.json, against real OpenAI and Pinecone
```

The unit tests replace the LLM and Pinecone with fakes and cover:
- the applicability rules
- each planner guard
- citation filtering
- the API

`tests/test_evaluation.py` maps each case's `expected_action` to a status and
checks the outcome:
- defect cases must cite the right defect, and never another region's defect
- clarification cases must ask between 1 and 3 questions
- the outage case must abstain and record the error in the trace

### Latest live results

8 of 9 pass with `gpt-4o-mini`. The remaining case is **EVAL-003** (orders
missing from the dashboard). The agent finds the right cause: a timezone
filter issue, BUG-ORD-031, with no data deleted. But it labels it
`diagnosed` rather than `fix_recommended`. The defect is real and the fix is
a customer-side setting change, so either label is defensible. Results can
vary slightly between runs because the LLM is involved.

## Project layout

```
app/
  main.py                 FastAPI app
  config.py               settings from .env
  agents/                 LangGraph graph, nodes, prompts, state
  tools/                  customer lookup and the three search tools
  retrieval/              ingestion, Pinecone wrapper, applicability filter
  schemas/                request and response models
  services/diagnosis.py   runs the agent and shapes the API response
data/                     evidence, customers and evaluation cases
frontend/streamlit_app.py
tests/
architecture/architecture.mmd
```

## Limitations

- Customer data comes from a JSON file, not a real account service.
- Each search tool runs once per investigation with the complaint text as
  the query. The agent doesn't rewrite queries.
- Confidence is the LLM's own rating, not a calibrated score.
