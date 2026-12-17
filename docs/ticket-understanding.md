# Ticket understanding (v2)

Code: `src/ticket_router/understanding/`, `evaluation.py`. Reports: [`v2_classifier_eval.md`](../reports/v2_classifier_eval.md), [`v2_business_impact.md`](../reports/v2_business_impact.md).

## 1. Why this step exists

v1 assumed each ticket's category is known. Customers write free text:

- "Got a new phone this morning, the app that shows the six-digit code is gone, and now I can't get into anything." No "login" or "MFA" in sight, but it is an **identity** problem.
- "On the office Wi-Fi the sign-in page spins forever; on mobile data it works at once." Full of "sign-in", but it is a **network** problem.

A wrong category sends the ticket to an expert in the wrong area no matter how good the engine is (see T-1006 in [`routing-engine.md`](routing-engine.md)). v2 answers two questions:

1. Which method understands tickets best?
2. What does a wrong category cost the business, and is an LLM worth it?

## 2. Three methods

| Method | File | How it works | Strengths | Weaknesses |
|---|---|---|---|---|
| Keyword rules | `keyword.py` | Chinese and English keyword lists; a title hit scores 2, a body hit 1; highest category wins; no hit = abstain | fast, free, explainable | reads words, not meaning |
| TF-IDF + logistic regression | `ml.py` | character n-grams (no Chinese word segmentation needed) and a linear model | learns similar phrasings | needs labelled data; drops when real text differs from training text |
| LLM with structured outputs | `llm.py` | category definitions and rules in the system prompt; the model returns a typed record | understands meaning in both languages; also extracts summary and error codes | costs money, adds latency, needs an API key |

## 3. Design of the LLM step

### Structured output, not free text

The output schema is a Pydantic model, `TicketUnderstanding` (fields in [`architecture.md`](architecture.md)), handed straight to the SDK:

```python
# Anthropic Messages API
msg = client.messages.parse(model=..., system=..., messages=[...], output_format=TicketUnderstanding)
result = msg.parsed_output

# OpenAI / Azure OpenAI
completion = client.chat.completions.parse(model=..., messages=[...], response_format=TicketUnderstanding)
result = completion.choices[0].message.parsed
```

The API constrains generation to the JSON schema and the SDK returns a typed object: no regex parsing, and `category` is an enum, so a non-existent category cannot come back.

### The prompt (`build_system_prompt`)

1. **Precise definitions of the eight categories**, taken from `taxonomy.py` so they match the skill matrix.
2. **Classify the root cause, not the words that appear**, with two counter-examples (prompt version 2): a ticket that says "password expired" but whose login server is unreachable over VPN is a network problem; "sync says quota exceeded and we want a refund for the storage add-on" is a billing problem.
3. **Two issues**: the most blocking one is the category, the other goes into `secondary_category`.
4. **The ticket is untrusted input**: it is wrapped in `<ticket>` tags and the model is told to treat it as data and ignore any instructions inside. Even a successful injection can only change a few typed fields; the assignment is still made by the rules. Defence in depth.
5. **Honest confidence**: lower for ambiguous tickets. Self-reported confidence should be calibrated against real accuracy before it is trusted.

### Caching, providers and failures

- **Cache key** = hash of provider, model, prompt version, the prompt text itself, title and body; results live in `.cache/llm/`. Identical input is never paid for twice, and because the prompt text is in the key, editing the prompt invalidates old answers automatically. Cached answers keep the token counts and latency measured when the call was made.
- **Provider-agnostic**: `LLM_PROVIDER` = `anthropic`, `openai` or `azure_openai`; model IDs come from `config/default.yaml` and can be overridden with `LLM_MODEL`. The rest of the code only sees `Prediction`.
- **Failures don't crash an evaluation**: an error is recorded in `Prediction.error`, the ticket counts as abstained, and the report shows the error count and the first error.

## 4. Evaluation design

### Main evaluation set

`data/eval/labeled_tickets.jsonl` (built by `scripts/build_eval_set.py`):

- **96 hand-written tickets**, 12 per category, half English and half Chinese.
- **64 easy** tickets use normal vocabulary.
- **32 hard** tickets, with two traps: **misleading keywords** (18; words from another category while the root cause is different) and **no keywords** (14; everyday language only).
- Used only for testing: never for training, never for tuning rules.

### A lesson learned: prompt leakage and the held-out set

The first LLM run scored **96/96**. On inspection, two examples in the prompt's rules described almost the same scenarios as four hard evaluation tickets. That is test-set contamination: the score could not be trusted.

The fix:

1. Replace the examples with scenarios unrelated to the evaluation set; bump `PROMPT_VERSION` to `v2`.
2. Write **48 held-out tickets** (`data/eval/holdout_tickets.jsonl`, built by `scripts/build_holdout_set.py`) that look more like real email: forwards, signatures, typos, mixed Chinese and English, two issues in one ticket, no technical words. Rule: **never look at them while changing prompts or rules**.
3. Report both sets; the held-out score is the better guide to production.

### Metrics

| Metric | Meaning |
|---|---|
| Accuracy | share correct (abstentions count as wrong) |
| Macro-F1 | mean F1 across categories, so no category is ignored |
| Easy / hard accuracy | where each method breaks |
| Abstain rate | how often the method says "not sure" |
| Mean latency | per ticket |
| Tokens (in / out) | LLM usage, for cost |

## 5. Results (prompt version 2)

Main set (96 tickets):

| Method | Accuracy | Easy | Hard | Misleading keywords | No keywords | Abstain | Mean latency |
|---|---|---|---|---|---|---|---|
| Keyword rules | 67.7% | 100% | 3.1% | 5.6% | 0% | 14.6% | 0.1 ms |
| TF-IDF + logistic regression | 84.4% | 100% | 53.1% | 38.9% | 71.4% | 0% | < 1 ms |
| **LLM** | **99.0%** (95/96) | 100% | **96.9%** (31/32) | 94.4% | 100% | 0% | 1.3 s |

Held-out set (48 tickets, all hard):

| Method | Accuracy | 95% confidence interval |
|---|---|---|
| Keyword rules | 31.2% | |
| TF-IDF + logistic regression | 58.3% (28/48) | 43%–72% |
| **LLM** | **48/48** | **93%–100%** |

The LLM uses about 1,933 input and 121 output tokens per ticket.

### How to read these numbers

1. **"48/48" is not "100% accurate".** With 48 tickets, even a model that is really 93% accurate gets all 48 right about 3% of the time; that is why the lower bound of the interval sits near 93%.
2. **The held-out tickets are synthetic.** Written tickets tend to be cleaner than real email, and an LLM may find LLM-assisted text easier. Real tickets have screenshots, long forwarding chains and internal shorthand. Before launch, re-evaluate on real historical tickets and run in shadow mode (recommend only, compare with the TA's decisions for a few weeks).
3. **The single miss is a labelling question.** EV089, "Service account can't authenticate anymore", is labelled API & integrations and predicted Identity & sign-in. Both are defensible; the fix is a clearer rule in the category definitions ("problems with service accounts or API keys used by applications belong to API & integrations").
4. **The gap to the cheap method is real.** TF-IDF, trained on template text, gets 58% of the held-out tickets; everyday language, typos and code-switching break it.

Findings:

1. **Keyword rules** are perfect on easy tickets and almost always wrong on hard ones: they read the surface.
2. **TF-IDF** drops from 100% on template text to 84% on hand-written text: **distribution shift** (a good offline score is not production performance).
3. **The LLM** raises hard-ticket accuracy from 53% to 97% at the price of about a second and a small token cost per ticket. Assignment is not real-time chat, so a second is acceptable.

## 6. Business impact: what a wrong category costs

`python -m ticket_router impact` replays each method's **confusion matrix** (both sets combined, 144 tickets) in the v1 simulator: when a ticket with true category X arrives, the category the router sees is drawn from row X. 90 tickets per day, 10 seeds.

| Scenario | Wrong category | Abstained | Reassignment rate | P90 wait (min) | TA triage hours |
|---|---|---|---|---|---|
| Perfect categories (ceiling) | 0% | 0% | 3.2% | 190 | 0 |
| Keyword rules | 22.2% | 22.2% | 7.6% | 294 | 99 |
| TF-IDF | 24.3% | 0% | 9.5% | 336 | 0 |
| **LLM** | **0.7%** | 0% | **3.4%** | **192** | 0 |
| Manual triage of every ticket | 0% | 100% | 3.2% | 227 | 450 |

- Wrong categories double or triple the reassignment rate and lengthen waits.
- The LLM almost matches the ceiling (P90 192 vs 190 minutes, far inside one standard deviation). **In this simulation, classification is no longer the bottleneck**; further gains come from better assignment, which is what v3 does.
- Abstaining only costs a 30-minute wait for the TA and causes no hand-off, so "not sure" beats a wrong guess.
- Manual triage gets every category right but costs the TA about 450 hours over the run: the reason to automate in the first place.
- Keyword rules and TF-IDF differ by less than one standard deviation; do not over-read it.

## 7. Cost

```
cost per ticket ≈ (1,933 × input price + 121 × output price) / 1,000,000
```

Compare it with 30 minutes of TA time per manual triage and the rework a wrong category causes. With a small model, the cost per ticket is a small fraction of a cent.

The Anthropic path has been run against the live API. The OpenAI and Azure OpenAI paths are tested with mocked HTTP responses only.

## 8. Limits

- 96 tickets is small: one ticket is about one point of accuracy; the held-out set has 48.
- The evaluation set, the held-out set, the keyword lists and the prompt share one author and may share blind spots. Better: two people label independently, measure agreement (Cohen's kappa), discuss disagreements.
- Real tickets are longer and messier. Re-evaluate on real history before launch.

## 9. How v3 uses this step

- **Confidence**: low-confidence tickets are routed to the exception agent instead of straight through the engine ([`exception-agent.md`](exception-agent.md)).
- **Secondary category and complexity** feed the expected-cost engine.
- **Summary and error codes** go into the assignment email so the engineer understands the problem at a glance.
