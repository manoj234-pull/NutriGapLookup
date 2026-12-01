# Golden dataset — 300 real-source cases

**Current export:** `golden_dataset_current.csv`. It contains all 300 original input/output pairs with the recorded clinician decisions applied, explicit response policies, conditional macronutrient comparisons and a separate guideline-weight protein benchmark. `decision_applications.jsonl` records these additions by case ID; `decision_coverage.json` verifies 300/300 coverage. This is one dataset. No repeated clinician questionnaire or new case-by-case sign-off is required to derive these labels from the settled rules.

Inputs absent from the source remain unknown: actual measured weight, confirmed supplement intake and clinical eligibility. An expected answer that correctly reports missing information is a completed evaluation label for that available record. It is not a completed individual clinical assessment.

`inputs.jsonl`, `expected_answers.jsonl` and `golden_dataset.csv` retain the original frozen baseline version so historical scores remain reproducible. The current export joins that baseline with the decision applications; no original source records, splits or past results were overwritten. Rebuild the derived export with `python -m evals.apply_clinician_decisions`.

Use inputs.jsonl for agent requests and expected_answers.jsonl only for scoring. golden_dataset.csv mirrors the lesson test_id/query_type/user_query/expected_tools/ground_truth structure; user_query holds observed structured data, not fabricated patient speech. Expected tool names currently cover the existing total-calculation component only.

300 unique participants; 150 development, 150 reserved validation. Keep all days of each participant together. Reserved means no agent tuning on those cases; the draft was already available in a workbook, so never-human-exposed status is not asserted. Never overwrite this version.

The clinician approved shared comparison and missing-data rules. This set applies those rules and published totals; it does not claim 300 individual clinical approvals. All expected answers correctly remain partial because measured weight, supplements and surgical eligibility are absent from the loaded records. Conditional food-only reference arithmetic is not a diagnosis or a complete nutrition assessment.

This is ready for offline calculation/partial-answer evaluation, not a completed clinical end-to-end gold set or balanced router dataset. Report this coverage limitation in every evaluation. Remaining clinical workflow coverage requires real-source enrichment; do not fabricate cases.
