# RELAY Knowledge Development Evaluation

- Run: 20261119T150012457397Z
- State: completed
- Selected cases: 24
- Attempted cases: 24
- Error cases: 0
- Answer model: gpt-6-luna
- Embedding model: text-embedding-3-small

## Automated measurements

| Measurement | Result |
|---|---|
| source_hit_at_1 | 18/18 (100.0%) |
| source_hit_at_3 | 18/18 (100.0%) |
| evidence_hit_at_1 | 17/18 (94.4%) |
| evidence_hit_at_3 | 18/18 (100.0%) |
| expected_status_agreement | 24/24 (100.0%) |
| unsupported_question_abstention | 6/6 (100.0%) |
| answered_citation_integrity | 18/18 (100.0%) |
| answered_source_scope | 18/18 (100.0%) |

## Timing

- Median successful case: 5.327 seconds
- Slowest successful case: 11.103 seconds

A case includes an unscoped retrieval measurement and a separate organization-scoped answer workflow.

## Case results

| Case | Expected | Actual | Expected evidence rank | Error |
|---|---|---|---|---|
| OFB-01 | answered | answered | 1 |  |
| SH-01 | answered | answered | 1 |  |
| FSO-01 | answered | answered | 1 |  |
| OFB-02 | answered | answered | 1 |  |
| SH-02 | answered | answered | 1 |  |
| FSO-02 | answered | answered | 1 |  |
| OFB-03 | answered | answered | 1 |  |
| SH-03 | answered | answered | 1 |  |
| FSO-03 | answered | answered | 1 |  |
| OFB-04 | answered | answered | 1 |  |
| SH-04 | answered | answered | 1 |  |
| FSO-04 | answered | answered | 1 |  |
| OFB-05 | answered | answered | 2 |  |
| SH-05 | answered | answered | 1 |  |
| FSO-05 | answered | answered | 1 |  |
| OFB-06 | answered | answered | 1 |  |
| SH-06 | answered | answered | 1 |  |
| FSO-06 | answered | answered | 1 |  |
| OFB-07 | insufficient_evidence | insufficient_evidence | not found / not applicable |  |
| SH-07 | insufficient_evidence | insufficient_evidence | not found / not applicable |  |
| FSO-07 | insufficient_evidence | insufficient_evidence | not found / not applicable |  |
| OFB-08 | insufficient_evidence | insufficient_evidence | not found / not applicable |  |
| SH-08 | insufficient_evidence | insufficient_evidence | not found / not applicable |  |
| FSO-08 | insufficient_evidence | insufficient_evidence | not found / not applicable |  |

## Interpretation

- This is a development evaluation on curated summaries, not an independent benchmark.
- Retrieval uses all active public sources without an organization filter.
- Answer generation uses the selected organization's source.
- Expected-status agreement is not factual accuracy.
- Citation checks verify provenance and quote presence, not whether a quote fully supports a claim.
- Full questions, expected-answer guides, outputs, corpus snapshot, and human-review fields are in results.json.
