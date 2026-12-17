# Northstar Customer Complaint Root-Cause Agent

An investigation agent for Northstar Commerce support. You give it a
customer complaint, which may be vague or misleading, plus any details you
know. It then:

1. extracts the facts and marks which ones it inferred
2. looks up the account
3. searches support tickets, known defects, product docs and release notes
4. keeps only evidence that applies to this customer and is still current
5. decides whether to ask up to 3 questions, diagnose, recommend a fix,
   escalate, or stop with "insufficient evidence"

Every cause and action it returns cites source IDs, and every step appears in
a trace.

| Status | Meaning |
|---|---|
| `diagnosed` | An applicable known defect explains the complaint (resolved) |
| `fix_recommended` | The customer's own settings or usage explain it, and they can fix it (resolved) |
| `clarification_required` | Missing details could change the answer, so it asks up to 3 questions |
| `escalated` | A human needs to investigate, for example because the documented workaround already failed |
| `abstained` | Insufficient evidence. The response lists the information needed next |

## Architecture

The source is `architecture/architecture.mmd`. The same diagram:

```mermaid
flowchart TD
    USER([Support agent]) --> UI

    subgraph CLIENT["UI"]
        UI["Streamlit app<br/>frontend/streamlit_app.py<br/>complaint + optional metadata,<br/>clarification answers, outage toggle"]
    end

    UI -->|"POST /investigate (JSON)"| API

    subgraph BACKEND["API layer"]
        API["FastAPI app/main.py<br/>Pydantic validation<br/>schemas/request.py, response.py"]
        SVC["Diagnosis service<br/>services/diagnosis.py"]
        API --> SVC
    end

    SVC -->|"investigate()"| ANALYZE

    subgraph AGENT["LangGraph agent - app/agents"]
        STATE[("InvestigationState<br/>complaint, metadata, answers,<br/>analysis, customer_context,<br/>tickets / defects / documents,<br/>executed_tools, limits, trace,<br/>token counters, diagnosis")]
        ANALYZE["analyze_complaint<br/>facts tagged stated / provided /<br/>inferred / unknown, search query"]
        PLAN{"planner<br/>fixed guards first, then LLM:<br/>limits, no account, lookup or<br/>search failure, round-2 rules"}
        EXEC["execute_tool<br/>runs one tool, records<br/>source IDs, filtered items,<br/>timing or error"]
        DIAG["diagnosis<br/>LLM, citation check,<br/>rule-capped confidence,<br/>escalation guard"]
        FINISH["finish<br/>clarify / escalate /<br/>insufficient evidence"]

        ANALYZE --> PLAN
        PLAN -->|"tool action"| EXEC
        EXEC -->|"result or error"| PLAN
        PLAN -->|"diagnose"| DIAG
        PLAN -->|"ask / escalate / abstain"| FINISH
        ANALYZE -.-> STATE
        PLAN -.-> STATE
        EXEC -.-> STATE
        DIAG -.-> STATE
    end

    subgraph TOOLS["Tools - app/tools"]
        CL["customer_lookup"]
        TS["search_tickets"]
        DS["search_defects"]
        DOC["search_documents<br/>docs + release notes"]
    end

    EXEC --> CL
    EXEC --> TS
    EXEC --> DS
    EXEC --> DOC

    subgraph RETRIEVAL["Retrieval - app/retrieval"]
        VS["vector_store.py<br/>semantic search,<br/>document_type filter"]
        FILT["filters.py<br/>applicability: region, environment,<br/>version, feature flag<br/>precedence: status, fixed_in, newest first"]
        VS --> FILT
    end

    TS --> VS
    DS --> VS
    DOC --> VS

    subgraph STORES["Data stores"]
        PC[("Pinecone document index<br/>northstar-complaints,<br/>namespace northstar-evidence")]
        CUST[("data/customers.json")]
    end

    CL --> CUST
    VS <-->|"EmbedQuery on chunk_text"| PC

    subgraph MODELS["Model services"]
        LLM["OpenAI chat model<br/>OPENAI_MODEL, temperature 0<br/>analysis, planner, diagnosis"]
        EMB["Pinecone integrated embedding<br/>llama-text-embed-v2, 1024-d, cosine"]
    end

    ANALYZE --> LLM
    PLAN --> LLM
    DIAG --> LLM
    PC --- EMB

    subgraph INGEST["Ingestion - app/retrieval/ingestion.py"]
        RAW["data/*.json<br/>tickets, defects, docs,<br/>release notes"]
        VAL["validate + normalize<br/>skip malformed records"]
        RAW --> VAL
    end
    VAL -->|"documents.upsert"| PC

    subgraph OBS["Logging and trace"]
        LOG["Python logging<br/>northstar.agent, request_id<br/>per step"]
        TRACE["Trace in response<br/>steps, source IDs, filtered items,<br/>errors, ms, tokens"]
    end
    STATE -.-> LOG
    STATE -.-> TRACE

    subgraph EVAL["Evaluation"]
        UNIT["pytest<br/>51 unit tests, fakes, no network"]
        LIVE["scripts/run_evaluation.py<br/>pytest -m live<br/>data/evaluation_cases.json"]
        REPORT["evaluation/results.md + .json<br/>pass/fail, recall, latency,<br/>tokens, cost, failure analysis"]
        LIVE --> REPORT
    end
    LIVE -->|"investigate()"| ANALYZE

    DIAG --> RESP["InvestigationResponse<br/>status, analysis, likely and ranked causes,<br/>confidence + reason, evidence, contradictions,<br/>action, escalation, info needed, trace, metrics"]
    FINISH --> RESP
    RESP --> SVC
    SVC --> API
    API --> UI
```

## How an investigation runs

1. **analyze_complaint** (LLM). Extracts these facts from the complaint:
   - symptom
   - product area
   - timing
   - version
   - error details
   - customer impact
   - fixes already attempted

   Each fact is tagged `stated`, `inferred` or `unknown`. Values typed into
   the form override the model's and are tagged `provided`. The facts also
   build the search query. If this step fails, the run continues with the raw
   complaint as the query.
2. **planner**. Fixed rules run before the LLM is consulted:
   - The tool-call limit (6) or iteration limit (10) is reached: stop.
   - There's no account ID and no metadata: ask 3 questions.
   - The account lookup failed: abstain.
   - Any search failed: abstain, so the agent never diagnoses from partial
     evidence.
   - A repeated tool call is turned into `diagnose`.
   - "Ask the customer" while searches remain unused is turned into the next
     search.

   Otherwise the LLM picks the next action from the allowed list. An unknown
   action becomes `abstain`.
3. **execute_tool**. Runs one of the four tools and records:
   - the query and document types searched
   - the source IDs kept
   - each filtered-out item with its reason
   - the duration, or the error
4. **diagnosis** (LLM). Returns ranked possible causes, supporting and
   contradictory evidence, the recommended action, escalation details and the
   information needed. The code then checks the answer:
   - It removes any citation that wasn't retrieved (the account ID counts as
     evidence).
   - It caps confidence using the rules in "Confidence method" below.
   - It converts "clarify" into "escalate" when the customer says a workaround
     already failed and a defect is cited.
   - On a second round, it converts "clarify" into "insufficient evidence".

## Retrieval and source precedence

- **Store.** A Pinecone document index with integrated embedding:
  `llama-text-embed-v2` embeds `chunk_text` (1024 dimensions, cosine).
- **Search.** Each tool runs a semantic search filtered inside Pinecone to its
  own `document_type`. This stops tickets and defects from crowding docs out
  of the top results.
- **Applicability** (`app/retrieval/filters.py`). A result only counts if it
  matches the customer's setup. Rejected items keep their reason in the
  trace.
  - **Region:** must match, or be `global`/`all`.
  - **Environment:** must match, or be `all`.
  - **Version:** checked against the customer's version of that product.
    Exact versions, families like `3.8.x`, and `all` are supported.
  - **Feature flag:** must be enabled on the account, or be `all`. Release
    notes skip this check because their flag is the one the release
    introduced.
- **Precedence.** These records are excluded:
  - records with status `draft`, `deprecated`, `superseded` or `archived`
  - defects marked `fixed`, when the customer already runs the `fixed_in`
    version

  Kept results are ordered newest first, then by similarity score.
- **Records added to demonstrate this:**
  - `DOC-CHECKOUT-00`: a superseded doc with unsafe "just retry" advice
  - `BUG-CHK-198`: fixed in 3.8.2
  - `TICKET-1009`: malformed, with an empty body. Ingestion skips it with a
    warning.

  For ACCT-006, the trace shows `BUG-CHK-198 - already fixed in 3.8.2` and
  `DOC-CHECKOUT-00 - status is superseded`.

## Confidence method

The model proposes a confidence. The code then caps it with fixed rules
(`app/agents/confidence.py`), and the final value is the lower of the two:

| Level | Rule |
|---|---|
| high | A resolved status, an applicable known defect cited (or the account record for `fix_recommended`), at least one other cited source agreeing, and no contradictory evidence |
| medium | Something is cited, but one of the high conditions is missing |
| low | Nothing is cited |
| none | Abstained |

`confidence_reason` says which rule applied, for example "Capped at medium:
no second source backs it up". It then adds the model's own one-line reason.

## Clarification policy

- The agent asks only when the answer could change the diagnosis. If the
  evidence already supports one conclusion, optional details go into
  `information_needed` instead of becoming questions.
- At most 3 questions per turn, and one round only. On the follow-up, the
  answers are added to the complaint as stated facts. An account ID in the
  answers, such as `ACCT-006`, is picked up automatically. The second round
  always ends with a diagnosis, a fix, an escalation or "insufficient
  evidence".

## Setup

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # then fill in your keys
python -m app.retrieval.ingestion   # load evidence into Pinecone (once, or after editing data/)
```

The Pinecone index must be a document index with integrated embedding on
`chunk_text`.

### Environment variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `OPENAI_API_KEY` | yes | | OpenAI chat model |
| `OPENAI_MODEL` | no | `gpt-4o-mini` | Model for analysis, planning and diagnosis. The results below used `gpt-4.1-mini` |
| `PINECONE_API_KEY` | yes | | Pinecone |
| `PINECONE_HOST` | yes | | Index host URL |
| `PINECONE_NAMESPACE` | no | `northstar-evidence` | Namespace for evidence |
| `ALLOW_FAILURE_SIMULATION` | no | `true` | Allows `simulate_failure` in requests. Set to `false` outside demos |
| `API_URL` | no | `http://localhost:8000` | Where the Streamlit app sends requests |

`.env` is git-ignored. All data in `data/` is synthetic.

## Running

```powershell
uvicorn app.main:app --reload            # API on :8000, interactive docs at /docs
streamlit run frontend/streamlit_app.py  # UI, in a second terminal
```

### Sample requests

```powershell
# Diagnosis, with optional metadata (tenant_id is accepted as a synonym for account_id)
curl -X POST http://localhost:8000/investigate -H "Content-Type: application/json" `
  -d '{"complaint": "Checkout fails whenever we combine a gift card with a discount code.", "tenant_id": "ACCT-006", "version": "3.8.2", "region": "UK", "environment": "production"}'

# Clarification follow-up: send the original complaint plus answers
curl -X POST http://localhost:8000/investigate -H "Content-Type: application/json" `
  -d '{"complaint": "Tax charged on my Canadian orders is incorrect.", "account_id": "ACCT-002", "clarification_answers": [{"question": "What is the destination postal code?", "answer": "M5V 2T6, order ORD-88412, apparel"}]}'

# Simulated retrieval outage
curl -X POST http://localhost:8000/investigate -H "Content-Type: application/json" `
  -d '{"complaint": "Checkout returns HTTP 500 after enabling the new checkout flow.", "account_id": "ACCT-001", "simulate_failure": "all"}'
```

Abridged response for the first request:

```json
{
  "status": "diagnosed",
  "analysis": {"facts": {"symptom": {"value": "Checkout fails when combining gift card with discount code", "source": "stated"},
                         "version": {"value": "3.8.2", "source": "provided"}}, "missing_facts": ["..."]},
  "diagnosis": {
    "likely_cause": "Known defect BUG-CHK-217 ...",
    "possible_causes": [{"cause": "BUG-CHK-217 ...", "likelihood": "high", "supporting_ids": ["BUG-CHK-217", "TICKET-1008"]}],
    "confidence": "high",
    "confidence_reason": "High: BUG-CHK-217 applies to this account and is backed by TICKET-1008, with nothing contradicting it. Model: ...",
    "supporting_evidence": [{"source_id": "BUG-CHK-217", "reason": "..."}],
    "recommended_action": "Disable gift_card_v2 for the tenant after confirming payment capture status ...",
    "escalation": {"team": "Platform Engineering", "when": "If disabling gift_card_v2 does not resolve ...", "include": ["correlation IDs", "timestamps", "..."]}
  },
  "trace": [{"step": "search_defects", "outcome": "success", "source_ids": ["BUG-CHK-217"],
             "filtered_out": [{"source_id": "BUG-CHK-219", "reason": "region US does not match UK"}], "duration_ms": 640}],
  "metrics": {"duration_ms": 31983, "llm_calls": 7, "input_tokens": 6275, "output_tokens": 1058, "tool_calls": 4}
}
```

## Tests and evaluation

```powershell
pytest                              # 51 unit tests, no network or keys needed
python scripts/run_evaluation.py    # 11 live cases -> evaluation/results.md and results.json
pytest -m live -v                   # the same live cases as pytest assertions
```

The unit tests replace the LLM and Pinecone with fakes. They cover:
- the applicability and precedence rules
- skipping malformed records
- every planner guard
- citation filtering
- the confidence cap
- the clarification round trip
- simulated failures
- trace contents
- API validation

The live evaluation runs `data/evaluation_cases.json` against the real
services. It checks:
- the expected status
- 1 to 3 questions for clarification cases
- that the right defect is cited, and never another region's defect
- that abstentions state the information needed
- that tool failures appear in the trace

### Latest results

[`evaluation/results.md`](evaluation/results.md) has the full table and the
failure analysis from the latest run. With `gpt-4.1-mini`, the last three
runs passed **11/11, 11/11 and 10/11**. The one failure was EVAL-003,
explained in the failure analysis below.

| Category | Cases |
|---|---|
| Direct resolution (defect or fix) | EVAL-001, 003, 006, 007 |
| Clarification | EVAL-002, 004, 005, 008 |
| Escalation | EVAL-010 |
| Insufficient evidence | EVAL-011 |
| Tool / retrieval failure | EVAL-009 |

**Latency and cost:**
- About 25 seconds per case on average. A full investigation makes 6 to 7
  LLM calls.
- Fail-fast paths are quicker: a missing account takes about 3 seconds and
  an outage about 7 seconds.
- About 6,800 tokens per case.
- The whole 11-case run costs about $0.04, at approximate `gpt-4.1-mini` list
  prices.

Most of the time goes on sequential LLM calls. Two easy improvements would be
running the three searches in parallel and skipping the planner call when the
next search is obvious.

**Failure analysis from development:**
- Before the status decision order was added to the prompt:
  - EVAL-010 (workaround already failed) asked the customer to confirm the
    flag instead of escalating.
  - EVAL-001 was labelled `fix_recommended` because disabling a flag looked
    like a customer-side fix.
  - EVAL-011 forced a match to an unrelated orders defect.
- Three fixes resolved these:
  - an explicit decision order in the diagnosis prompt (escalate, then
    abstain, then the rest)
  - a rule that feature flags are changed by support
  - an `attempted_fixes` fact, plus a code guard that converts "clarify" into
    "escalate" when a workaround already failed
- **EVAL-003 (orders missing from the dashboard)** is the one case that still
  varies. The agent always finds the right cause: BUG-ORD-031, a timezone
  boundary in the date filter, with no data lost. It cites the right
  evidence every time. What changes is the label: sometimes `diagnosed`,
  sometimes `fix_recommended`. The defect is real, but its workaround
  (changing the timezone or date range) is something the customer can do
  themselves, so the case sits on the boundary between the two statuses.
  A fix would be a code rule like the escalation guard: when the cited
  defect's workaround only touches customer settings, return
  `fix_recommended`.
- Expect occasional variation between runs, because the LLM is involved.
  `expected_confidence` is reported in the results but not used for
  pass/fail. For example, EVAL-006 came out medium rather than high because
  the model cited `TICKET-1006` and `DOC-TAX-01` but not the account record.

## Demo script

1. **Diagnosis.** Pick the "UK gift card checkout" example (ACCT-006) and
   click Investigate. Show:
   - the stated and inferred facts
   - BUG-CHK-217 as the cause
   - high confidence and its reason
   - the escalation path
   - the trace with source IDs and filtered items (BUG-CHK-219 for region,
     BUG-CHK-198 as already fixed, DOC-CHECKOUT-00 as superseded)
2. **Clarification.** Pick "Canadian tax" (ACCT-002). It asks for the postal
   code and product category. Answer, for example "M5V 2T6, apparel", and
   click Continue investigation. It diagnoses BUG-TAX-044, or explains why
   the defect doesn't apply.
3. **Failure.** Pick any example, tick "Simulate retrieval outage" under
   Testing options, and click Investigate. The result is "Insufficient
   evidence", with the error in the trace and no invented cause.
4. *(Optional)* "Workaround failed" (ACCT-001) shows an escalation.

## Changing a rule live

- **Defect rule.** Edit a record in `data/known_defects.json`. For example,
  change BUG-CHK-217's `region` to `US`, or set `"status": "fixed"` with
  `"fixed_in": "3.8.2"`. Then run `python -m app.retrieval.ingestion` and
  re-run EVAL-007. The defect now shows in `filtered_out` with the reason,
  and the agent no longer blames it.
- **Applicability rule.** Edit `applicability_issue` in
  `app/retrieval/filters.py`, for example to add a date cutoff. Run `pytest`,
  then re-run a case. Ingestion isn't needed.
- **Complaint.** Type any variation into the UI or the API. Adding "we
  already disabled the flag" to EVAL-007's complaint should turn the
  diagnosis into an escalation.

## Model assumptions

- Any OpenAI chat model that returns JSON reliably at temperature 0 should
  work. Development used `gpt-4o-mini` and `gpt-4.1-mini`.
- The model never sees chain-of-thought instructions. It returns a short
  rationale, and the trace records actions and reasons, not reasoning.
- Embeddings come from Pinecone's hosted `llama-text-embed-v2`. No separate
  embedding API key is needed.

## Project layout

```
app/
  main.py                 FastAPI app, logging setup
  config.py               settings from .env
  evaluation.py           shared checks for the live evaluation
  agents/                 graph, nodes, prompts, state, confidence rules
  tools/                  customer lookup + three evidence search tools
  retrieval/              ingestion, Pinecone wrapper, applicability/precedence
  schemas/                request and response models
  services/diagnosis.py   runs the agent and shapes the API response
data/                     synthetic evidence, customers, evaluation cases
frontend/streamlit_app.py
scripts/run_evaluation.py
evaluation/               generated results
tests/
architecture/architecture.mmd
```

## Reused code and references

- I built the code for this scenario on top of these libraries and their
  documentation: LangGraph (`StateGraph`), LangChain OpenAI (`ChatOpenAI`),
  the Pinecone Python SDK v11 documents API
  (`index.documents.upsert/search`, `EmbedQuery`), FastAPI, Pydantic and
  Streamlit. No external reference implementation was copied.
- An AI coding assistant (Kiro) helped write and refactor the code, tests
  and documentation. I reviewed and tested the output.

## Limitations

- Customer data comes from a JSON file, not a real account service.
- Each search tool runs at most once per investigation, with one query built
  from the analysis. The agent doesn't rewrite queries.
- Without an account ID, the metadata typed into the form can stand in for
  account data, but no feature flags are known. Flag-specific defects can't
  match in that case.
- Confidence is rule-capped, not statistically calibrated.
- Only one clarification round is supported, and the API keeps no
  conversation state. The client sends the original complaint again with the
  answers.
- LLM output can vary slightly between runs.
- Live tests need network access and API keys.
