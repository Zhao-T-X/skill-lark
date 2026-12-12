# Scoring Rubric

All scores are **heuristic ratings from 0 to 100**, not probabilities. Assign a score only when there is supporting evidence; lower confidence when the inventory is incomplete or the conclusion depends on inference.

## Dimensions

| Dimension | What to compare | Anchors |
|---|---|---|
| Functional overlap | Goals, inputs, outputs, and work each skill performs | 0 = distinct responsibilities; 25 = same broad domain only; 50 = some repeated steps or outputs; 75 = substantially same task and result; 100 = effectively duplicate capability |
| Trigger overlap | Descriptions, trigger examples, scope, and conditions for loading | 0 = separate use cases; 25 = adjacent cases; 50 = a meaningful shared subset; 75 = likely to match the same ordinary request; 100 = effectively identical triggers |
| Instruction conflict | Required behavior for the same task and conditions | 0 = compatible; 25 = mild tension, easy to satisfy together; 50 = competing preferences that may alter output; 75 = direct disagreement on an important behavior; 100 = mutually exclusive requirements for the same condition |
| Overall interference risk | Heuristic rating of possible confusion or incompatible behavior when both skills apply | Consider trigger overlap first, then functional duplication and instruction conflict. A conflict that cannot be triggered together is not high runtime risk. Explain the factors; do not mechanically average dimensions or call this a probability. |

### Calibration Guards

- Shared vocabulary or the same broad domain alone is not functional duplication; keep functional overlap at **25 or below** unless the skills share actual steps, outputs, or responsibilities.
- When one skill is a narrow specialization of another and their instructions are compatible, overall interference risk is **low (0–33)** unless evidence shows a common request triggers competing behavior or duplicated outputs.
- A **high** overall score requires strong trigger overlap (67+) and either a material instruction conflict (67+) or substantial functional duplication (75+). Explain the evidence for both conditions.
- Do not raise a score just because two skills could theoretically appear together. Name the concrete request condition that would cause the overlap.

Use these bands for every score:

- **Low:** 0–33
- **Medium:** 34–66
- **High:** 67–100

For overall risk, high trigger overlap plus direct conflict or strong functional duplication is normally high. A broad conflict with little trigger overlap is normally low or medium; explain the conditions that would make both apply.

## Confidence

- **High:** Full relevant `SKILL.md` content and supporting files were read; trigger and behavior are explicit and directly quoted.
- **Medium:** Full relevant skill files were read, but some details are ambiguous or the relationship depends partly on interpretation.
- **Low:** Only user-provided excerpts/metadata were available, relevant sources were unreadable, or the conclusion is largely speculative.

Confidence describes evidence quality, not likelihood that the Agent will invoke a skill.

## Evidence and Calibration

1. Cite each skill's source path and quote the exact trigger or instruction supporting the finding.
2. Separate observed facts (“both descriptions include technical documentation”) from interpretation (“may compete on API reports”).
3. Treat lexical similarity as a candidate-finding signal only. Similar names or terms do not establish functional duplication.
4. Do not infer activation priority, simultaneous loading, or actual impact unless the supplied runtime records show it.
5. If content is truncated, unreadable, skipped, or only an excerpt, lower confidence and state the coverage gap.
6. When logs are explicitly authorized and inspected, report the exact source/time scope and observed sample separately. Do not extrapolate a sample into a future probability.

## Example Calibration

- **Complementary, low risk:** A general technical-writing skill asks for a concise summary; an API reference skill requires endpoint schemas and examples. If the API skill has a narrow API-doc trigger, their tasks complement each other. Mention that the summary can coexist with the required details; do not call them duplicates because both discuss documentation.
- **Overlapping with a real tension:** A user-facing-doc skill triggers on technical documentation and requires concise output; a report skill also triggers on technical documentation and requires comprehensive context without omissions. Cite both trigger descriptions and both behavior rules. Score trigger overlap and instruction conflict separately; recommend narrowing a trigger or clarifying precedence. Without runtime records, describe the overall score as a static heuristic, never as the chance of conflict.
