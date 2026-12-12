# Report Format

Start with coverage and the highest-impact findings. Keep the report concise; include only pairs or clusters with a meaningful relationship, plus complementary cases that could otherwise be mistaken for duplicates.

## Required Structure

### Coverage

- Agent/workspace roots scanned and their scope (user, project, explicit).
- Skills found and analyzed.
- Missing roots, parse errors, unreadable files, truncated files, skipped files/directories, and candidate pairs omitted by the cap.
- State whether the analysis is static only or includes explicitly authorized runtime records.

### Summary

State the number of actionable findings and the most important next step. If no meaningful overlaps or conflicts were found, say so without inventing a risk.

### Findings

For each actionable pair or cluster, use:

```markdown
#### <skill-a> ↔ <skill-b> — <short finding>

- Sources: `<path-a>`; `<path-b>`
- Relationship: duplicate / overlapping / conflicting / complementary
- Functional overlap: <score>/100 — <low|medium|high> (confidence: <low|medium|high>)
- Trigger overlap: <score>/100 — <low|medium|high> (confidence: <low|medium|high>)
- Instruction conflict: <score>/100 — <low|medium|high> (confidence: <low|medium|high>)
- Overall interference risk: <score>/100 — <low|medium|high> (confidence: <low|medium|high>)
- Evidence:
  - `<path-a>`: “<exact excerpt>”
  - `<path-b>`: “<exact excerpt>”
- Why it matters: <concrete user-visible consequence, conditional where appropriate>
- Recommendation: <smallest useful change; do not apply it>
```

Do not include dimensions that cannot be supported; instead mark them “not enough evidence” and lower confidence. Never invent line numbers or quote text not present in the inventory.

### Limits

State that static scores are heuristic assessments, **not measured runtime probabilities**. Name incomplete coverage that could change the findings.

### Optional Runtime Review

Only after explicit permission and actual record inspection, add a separate section with the authorized sources and time range, observed examples, and limits of that sample. Include only the minimum redacted evidence needed; never paste full records or raw conversations, create separate exports, or upload them to external services. Do not merge this evidence into the static score without explaining the distinction. If the host's processing or retention cannot be established, disclose that before reading and request permission to process records in this environment; otherwise ask the user for redacted excerpts.
