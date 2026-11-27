# RELAY Knowledge Development Evaluation

- Run: 20261119T145924918493Z
- State: completed
- Selected cases: 3
- Attempted cases: 3
- Error cases: 0
- Answer model: gpt-6-luna
- Embedding model: text-embedding-3-small

## Automated measurements

| Measurement | Result |
|---|---|
| source_hit_at_1 | 3/3 (100.0%) |
| source_hit_at_3 | 3/3 (100.0%) |
| evidence_hit_at_1 | 3/3 (100.0%) |
| evidence_hit_at_3 | 3/3 (100.0%) |
| expected_status_agreement | 3/3 (100.0%) |
| unsupported_question_abstention | Not applicable |
| answered_citation_integrity | 3/3 (100.0%) |
| answered_source_scope | 3/3 (100.0%) |

## Timing

- Median successful case: 6.071 seconds
- Slowest successful case: 9.014 seconds

A case includes an unscoped retrieval measurement and a separate organization-scoped answer workflow.

## Case results

| Case | Expected | Actual | Expected evidence rank | Error |
|---|---|---|---|---|
| OFB-01 | answered | answered | 1 |  |
| SH-01 | answered | answered | 1 |  |
| FSO-01 | answered | answered | 1 |  |

## Interpretation

- This is a development evaluation on curated summaries, not an independent benchmark.
- Retrieval uses all active public sources without an organization filter.
- Answer generation uses the selected organization's source.
- Expected-status agreement is not factual accuracy.
- Citation checks verify provenance and quote presence, not whether a quote fully supports a claim.
- Full questions, expected-answer guides, outputs, corpus snapshot, and human-review fields are in results.json.
