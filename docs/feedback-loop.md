# Feedback loop: learning from Approve / Reject

## Goal

Every Approve or Reject teaches the scorer what this reviewer actually wants, so the clips above the threshold
get closer to the ones that would have been approved. Learning must never make the app worse than the
hand-tuned rule it starts from, and nothing it does may block or crash a job.

## What exists today

- `final = 0.4 × signal + 0.6 × AI`, keep at ≥ 6.0. Fixed weights.
- Reviews are a single `review` column on `clips` (approved / rejected / pending). Nothing reads them back.
- Only clips above the threshold are rendered, so only those get reviewed.

## Design

### 1. Labels: an append-only log, with reasons

- New table `feedback`: `clip_id, label, reason, source, created`. Every click is appended. The current label
  of a clip is its latest event. Undo ("pending") is an event too, so the history is never rewritten.
- Optional reject reason, one click: **boring**, **needs context**, **bad cut**, **bad captions / layout**,
  **duplicate**. Only *moment* reasons (boring, needs context, or no reason) teach the score.
  Bad cut, bad captions and duplicate are about the render or the batch, not the moment, so they are logged but not
  learned from. Otherwise a captioning bug would teach the scorer that a great moment is bad.
- Posted clips also learn from real views (below, *Labels from views*).

### 2. Features (all already stored for every candidate, nothing is re-downloaded)

The signal score, the AI score, audio / chat / most-replayed strengths, whether there is speech, words per
second, clip length, Hindi vs English, plus a small per-channel offset. Every feature uses a **fixed** scale, so
a model's weights mean the same thing no matter which clips it was trained on.

### 3. Model: logistic regression that starts as the current rule

- Bayesian (MAP) logistic regression, fitted with Newton steps in numpy (milliseconds, no new dependency).
- **The prior *is* today's rule.** The model starts at
  `z = k·(0.4·signal + 0.6·AI − 6)` and every other weight 0. With no labels it scores *exactly* like today.
  Each label pulls the weights away from the rule only as far as the evidence supports. The prior strength is a
  setting.
- The score keeps its meaning: `final = 6 + z / k`, on the same 0–10 scale, with the same threshold. The UI,
  the threshold setting and the approved-folder JSON are all unchanged.
- Guard rails: a higher AI score or signal score can never *lower* a clip's score (those weights are kept ≥ 0).
  The dead-air cap still applies on top. Channel offsets are shrunk harder than the global weights, so one
  streamer's few labels do not swing everyone.

### 4. Promotion: a new model has to earn it

- A candidate model is trained when the labels change (debounced, so a burst of clicks makes one model).
- It is only **activated** if:
  - there are at least 20 learnable labels, with at least 5 approvals and 5 rejections; and
  - in repeated 5-fold cross-validation, the learning recipe beats the plain rule on held-out reviews:
    lower log-loss, an AUC no worse than the rule's, and an AUC of at least 0.65. The AUC floor means
    random or contradictory verdicts never get a model activated just because it is less overconfident than the rule.
- Otherwise it is stored as `rejected`, with its numbers, and the current model stays.
- Every model is versioned in table `scorer_models` (weights, label count, metrics, status). Each clip records
  which scorer version scored it. **Rollback** to any earlier version, or back to the plain rule, is one click.
- If the stored model cannot be read or produces a bad number, scoring falls back to the plain rule and logs it.
  A job never fails because of the learner.

### 5. Exploration: fixing the "only reviewed what it already liked" bias

If only clips above the threshold are ever shown, the model never learns that some clips just below the line were
actually good. This is the standard selection-bias trap in recommenders. Each finished stream therefore also renders
up to **2 borderline clips** (scores between threshold − 1.5 and the threshold) picked at random and marked
**exploration** in the UI. Live mode does the same with a 15% chance per borderline moment. Both numbers are settings
(0 turns it off). The cost is a couple of extra downloads per stream, kept low because of YouTube's bot check.

### 6. Taste examples for the AI judge

Once there are labels, each judging request includes up to 6 of the reviewer's past verdicts (balanced approved /
rejected, same channel first, then same language; title, a short transcript excerpt, the verdict and the reason). This is
the usual way to personalise an LLM judge without fine-tuning. It is capped at about 800 tokens, and if
building the examples fails the request goes out exactly as before. Clips judged with examples are flagged, so their
AI scores can be told apart later.

### 7. Applying a new model to old streams

**Re-score** on a job re-applies the active model to all of its candidates (no API calls, no downloads).
Clips that newly cross the threshold appear under **Render missing**. Reviews are never touched.

### 8. Visibility

A "Learning" line in the header shows the active model, its label count and how it compares with the plain rule. A
small panel lists versions with Activate / Retrain. A clip card's score line names the scorer version that
produced it.

## How this compares with the market

| Practice | Who does it | Here |
|---|---|---|
| Fixed "virality score" from a hidden model | OpusClip, Vizard, Klap, Submagic | That's our starting point (rule + AI judge). |
| Learn from *this* user's choices | Not offered by the clipping tools; standard in recommenders | Bayesian logistic regression with the rule as prior: the textbook choice for tens to hundreds of labels. Deep models or fine-tuning need thousands of examples and would overfit. |
| Personalise an LLM judge | Common LLM-as-judge practice | Few-shot examples from past verdicts. |
| Exploration against selection bias | Epsilon-greedy / bandits in every feed recommender | Borderline exploration renders. |
| Offline gate, model registry, rollback | MLOps standard (MLflow-style) | Cross-validated promotion, versions in SQLite, one-click rollback. |
| Label noise handling | Reason codes in labelling tools | Reject reasons; render problems are not learned from. |

Not done on purpose:
- Transcript embeddings: the free Mistral key cannot call the embedding model.
- Fine-tuning the judge: too little data, and it costs money.
- Online A/B tests: there is one reviewer and no traffic.

## Fit for this PC

numpy only. Training on 1 000 labels is a few milliseconds on CPU, and storage is a few KB per model in the existing
SQLite file. No GPU, no new service, no new dependency. Exploration adds about 2 clip downloads per stream.


## Labels from views (added in 0.4.0)

Posted clips (posting.py) have their views read every few hours, and the views at ages 1, 3 and 7 days are kept.
Once a platform has enough posted clips of the chosen age (`views_min_posts`, default 8, at `views_age_days`,
default 3), each of those clips gets a label from how it did: its views are ranked among your other posted clips
of the same age on the same platform, and the bottom third (`views_miss_pct`) counts as *not worth it*, the rest
as *worth it*. A clip posted to several platforms gets its average rank.

- **Views win over the verdict** on the clips they cover. Approving says what you liked; views say what strangers
  watched, which is what the score is for. A posted clip you later un-approve still counts.
- **Ranked, not absolute.** A small channel learns as well as a big one, and a growing channel doesn't make every
  old clip look like a flop: each clip is compared with clips of the same age.
- **Same model, same safety.** The labels go into the same logistic model, with the same cross-validation gate:
  a scorer trained on them is used only if it beats the rule.
- Every clip that is posted was approved, so views can only split the approved side. Your rejections stay the
  examples of clearly bad moments.
