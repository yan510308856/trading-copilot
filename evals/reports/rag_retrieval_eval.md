# PA retrieval ablation · 40 held-out descriptions

## RRF before and after input truncation

R2 on the same 40 queries | Recall@3 | Recall@5 | MRR@5 | NDCG@5 | Q23 PA-DB-004 rank within five
--- | --- | --- | --- | --- | ---
Phase 1 · full lists | 0.5417 | 0.6417 | 0.6617 | 0.5724 | miss
Phase 2 · first 20 per list | 0.5417 | 0.6000 | 0.6567 | 0.5576 | miss

The Phase 1 test results including Q23 were already known. This is a paired regression check on existing descriptions, not a fresh holdout or an evaluation of generated market queries.

125 original English cards. Judgments were written with the corpus, not independently annotated. These are synthetic descriptions, not trading outcomes or a test of the reviewing model.

Mode | Recall@1 | Recall@3 | Recall@5 | MRR@5 | NDCG@5 | CE coverage@3 | CE exposure@3 | False insert@3 | P95 ms (1/3/5)
--- | --- | --- | --- | --- | --- | --- | --- | --- | ---
R0 bm25 | 0.3667 | 0.5042 | 0.5708 | 0.6383 | 0.5381 | 6/17 | 11/23 | 0/23 | 0.665/0.563/0.505
R1 dense | 0.3083 | 0.4583 | 0.5375 | 0.5571 | 0.4821 | 6/17 | 12/23 | 0/23 | 11.988/11.813/11.901
R2 hybrid_rrf | 0.3500 | 0.5417 | 0.6000 | 0.6567 | 0.5576 | 7/17 | 7/23 | 0/23 | 12.557/12.681/12.546
R3 hybrid_rerank | 0.3500 | 0.5417 | 0.6000 | 0.6567 | 0.5576 | 7/17 | 7/23 | 0/23 | 12.499/12.475/12.475

## Quota activity

Post-fusion substitutions at K = 1, 3 and 5 occurred on 0, 0 and 0 of 40 queries respectively.
With zero substitutions the reranker simply returns the fused ordering. Zero false promotions in that case gives no evidence of improved discrimination.

## Protocol

Corpus 5f4cad6775979a623d3dabc7c7c0ad23e65db3f843cabea74a819250d79ff08a · 13009 body words · 55111 estimated tokens vs 12000 budget. Maximum passage cosine 0.878319 across 7750 pairs.
BAAI/bge-small-en-v1.5@aa8f8b060edb00e03bfdd08813a2949946c8ba55/onnx-Q/fastembed-0.10.0/query-instruction-v1
Queries 2d6949af32dc580b7fcfcece785e75ce0756de9fe4bc24c3e086d636c6c19807 · pa-rrf-v2. Each input to RRF is truncated to its top 20. At K=1 the quota is disabled. RRF sums reciprocal ranks with offset 60. R3 scans the first 20 fused candidates for the highest fused counterexample with cosine strictly above 0.775. If none qualifies in the selected prefix, it replaces the last slot when available. K is run separately. A promoted card keeps its pre-quota score.
On 20 dev queries maximize twice the number with a relevant counterexample at three minus all incorrect promotions at three. Break ties by macro recall at three, then lower threshold. Parameters and label file frozen before test. No threshold fitting on the 40 held-out rows.
Recall averages the fraction of all labeled cards recovered per query, including labeled counterexamples. MRR uses the first relevant rank through five. Binary NDCG discounts by log2(rank + 1) against the ideal five. CE coverage counts queries with at least one labeled counterexample returned among those with such labels.
On queries without a labeled counterexample, exposure counts any counterexample in the first three. False insert counts only quota promotions. Unlabeled cards may still be useful. Nearest-rank P95 over 40 single calls per K and mode, rotating mode order, resident CPU model and index, including query embedding where used, excluding startup. No paid calls.

## Dev calibration

Threshold | Covered | Incorrect promotions | Recall@3
--- | --- | --- | ---
0.5 | 3 | 15 | 0.3750
0.55 | 3 | 15 | 0.3750
0.6 | 3 | 14 | 0.3750
0.625 | 3 | 14 | 0.3750
0.65 | 3 | 12 | 0.3750
0.675 | 3 | 10 | 0.3750
0.7 | 3 | 8 | 0.3750
0.725 | 3 | 2 | 0.3750
0.75 | 3 | 2 | 0.3750
0.775 | 3 | 0 | 0.3750
0.8 | 3 | 0 | 0.3750
0.825 | 3 | 0 | 0.3750
0.85 | 3 | 0 | 0.3750
0.9 | 3 | 0 | 0.3750
1.0 | 3 | 0 | 0.3750

## Paired cases at three

**Fusion gain · Q43** A climb from 24 to 44 gave back exactly half its distance. The latest settlement returned two points above that halfway price.
bm25 [PA-MC-012, PA-WG-003, PA-SG-006] → hybrid_rrf [PA-MC-003, PA-SB-005, PA-SB-007]. Gold gained PA-SB-007 (Testing the center of a large impulse). Recall 0.00 → 1.00.

**Lexical advantage · Q32** A descending line joining the two earlier lows projected to 26. The latest low pierced it by two points and finished one point back inside.
hybrid_rrf [PA-SB-006, PA-WG-018, PA-WG-001] → bm25 [PA-WG-003, PA-SB-006, PA-WG-012]. Gold gained PA-WG-003 (Overshoot and rapid return inside the rail). Recall 0.00 → 1.00.

**Quota gain** No strict gain observed.
**Quota loss** No strict gain observed.

## Where the rankings disagree

Q43 · PA-SB-007 · ranks R0/R1/R2/R3 within five = miss / 1 / 3 / 3. Giving back half of an advance corresponds to a midpoint retracement. The reference card uses a different pair of prices.

Q32 · PA-WG-003 · ranks R0/R1/R2/R3 within five = 1 / miss / miss / miss. The key observation is the return inside a projected lower boundary. A rising line or a reference to an earlier trough alone misses the overshoot.

Q23 · PA-DB-004 · ranks R0/R1/R2/R3 within five = miss / 1 / miss / miss. The intervening high is 47. The later high of 43 is outside the interval. This is a chronology question even though the description contains no pattern label.

## Per-query audit

ID | Gold | BM25@3 | Dense@3 | RRF@3 | Rerank@3 | Promoted
--- | --- | --- | --- | --- | --- | ---
Q21 | PA-DB-002, PA-CP-005, PA-CE-008 | PA-DB-011, PA-DB-010, PA-DB-002 | PA-SB-006, PA-CE-019, PA-CE-008 | PA-DB-002, PA-DB-010, PA-DB-011 | PA-DB-002, PA-DB-010, PA-DB-011 | —
Q22 | PA-DB-003, PA-CP-008, PA-CE-020 | PA-SG-002, PA-WG-008, PA-SG-004 | PA-SB-005, PA-CE-020, PA-WG-004 | PA-SG-002, PA-SB-005, PA-CE-020 | PA-SG-002, PA-SB-005, PA-CE-020 | —
Q23 | PA-DB-004, PA-CE-007 | PA-SB-005, PA-WG-019, PA-WG-010 | PA-DB-004, PA-CP-011, PA-SG-002 | PA-SB-005, PA-CE-019, PA-SG-011 | PA-SB-005, PA-CE-019, PA-SG-011 | —
Q24 | PA-DB-005 | PA-DB-005, PA-CP-006, PA-CP-011 | PA-DB-005, PA-CE-008, PA-SB-014 | PA-DB-005, PA-CE-008, PA-MC-001 | PA-DB-005, PA-CE-008, PA-MC-001 | —
Q25 | PA-DB-007, PA-SB-003 | PA-MC-015, PA-DB-014, PA-DB-017 | PA-CE-019, PA-MC-015, PA-DB-019 | PA-MC-015, PA-DB-019, PA-DB-017 | PA-MC-015, PA-DB-019, PA-DB-017 | —
Q26 | PA-DB-008, PA-DB-017 | PA-DB-008, PA-WG-005, PA-CE-003 | PA-CE-008, PA-WG-006, PA-DB-009 | PA-DB-008, PA-SB-007, PA-WG-015 | PA-DB-008, PA-SB-007, PA-WG-015 | —
Q27 | PA-DB-009 | PA-DB-009, PA-CE-003, PA-SG-012 | PA-SB-014, PA-SG-005, PA-CE-003 | PA-CE-003, PA-DB-009, PA-SB-014 | PA-CE-003, PA-DB-009, PA-SB-014 | —
Q28 | PA-DB-012 | PA-CE-005, PA-MC-011, PA-CP-014 | PA-SB-005, PA-DB-003, PA-MC-005 | PA-CE-005, PA-SG-001, PA-DB-007 | PA-CE-005, PA-SG-001, PA-DB-007 | —
Q29 | PA-DB-015, PA-CP-012, PA-CE-022 | PA-DB-015, PA-MC-017, PA-WG-019 | PA-SG-013, PA-DB-015, PA-CP-010 | PA-DB-015, PA-MC-017, PA-WG-011 | PA-DB-015, PA-MC-017, PA-WG-011 | —
Q30 | PA-DB-016, PA-CE-005 | PA-SB-017, PA-DB-009, PA-SB-012 | PA-DB-009, PA-SB-012, PA-DB-008 | PA-DB-009, PA-SB-012, PA-DB-016 | PA-DB-009, PA-SB-012, PA-DB-016 | —
Q31 | PA-WG-002, PA-CP-006 | PA-CP-006, PA-CP-005, PA-WG-002 | PA-CE-015, PA-MC-001, PA-CE-008 | PA-CP-006, PA-WG-007, PA-WG-002 | PA-CP-006, PA-WG-007, PA-WG-002 | —
Q32 | PA-WG-003 | PA-WG-003, PA-SB-006, PA-WG-012 | PA-SB-001, PA-SB-006, PA-SB-019 | PA-SB-006, PA-WG-018, PA-WG-001 | PA-SB-006, PA-WG-018, PA-WG-001 | —
Q33 | PA-WG-004 | PA-WG-019, PA-WG-004, PA-WG-016 | PA-WG-011, PA-CE-008, PA-WG-004 | PA-WG-004, PA-WG-019, PA-WG-015 | PA-WG-004, PA-WG-019, PA-WG-015 | —
Q34 | PA-WG-005, PA-CE-011 | PA-CE-017, PA-CE-003, PA-WG-010 | PA-WG-015, PA-WG-019, PA-WG-011 | PA-WG-015, PA-CE-003, PA-WG-019 | PA-WG-015, PA-CE-003, PA-WG-019 | —
Q35 | PA-WG-006 | PA-CE-009, PA-DB-011, PA-SB-018 | PA-WG-006, PA-CE-015, PA-WG-004 | PA-DB-011, PA-MC-007, PA-MC-001 | PA-DB-011, PA-MC-007, PA-MC-001 | —
Q36 | PA-WG-008, PA-CE-010 | PA-WG-008, PA-SB-018, PA-DB-011 | PA-SB-012, PA-WG-008, PA-WG-006 | PA-WG-008, PA-DB-016, PA-SB-012 | PA-WG-008, PA-DB-016, PA-SB-012 | —
Q37 | PA-WG-009, PA-CP-007, PA-CE-003 | PA-WG-019, PA-DB-014, PA-SG-006 | PA-SB-008, PA-SG-006, PA-DB-015 | PA-SG-006, PA-SB-008, PA-DB-015 | PA-SG-006, PA-SB-008, PA-DB-015 | —
Q38 | PA-WG-014 | PA-WG-014, PA-CP-008, PA-SG-003 | PA-WG-014, PA-CE-009, PA-WG-006 | PA-WG-014, PA-WG-006, PA-SB-006 | PA-WG-014, PA-WG-006, PA-SB-006 | —
Q39 | PA-SB-001, PA-CP-003, PA-CE-002 | PA-MC-001, PA-SB-018, PA-CE-002 | PA-WG-006, PA-SB-018, PA-WG-007 | PA-SB-018, PA-MC-001, PA-SB-014 | PA-SB-018, PA-MC-001, PA-SB-014 | —
Q40 | PA-SB-002, PA-MC-012 | PA-MC-012, PA-SG-013, PA-CE-007 | PA-SG-013, PA-MC-012, PA-WG-011 | PA-MC-012, PA-SG-013, PA-WG-011 | PA-MC-012, PA-SG-013, PA-WG-011 | —
Q41 | PA-SB-005 | PA-SB-015, PA-SG-004, PA-CE-017 | PA-DB-017, PA-CE-013, PA-CP-011 | PA-SG-012, PA-DB-002, PA-SG-004 | PA-SG-012, PA-DB-002, PA-SG-004 | —
Q42 | PA-SB-006, PA-CP-009 | PA-CP-009, PA-SB-001, PA-SB-006 | PA-DB-001, PA-CP-009, PA-SB-019 | PA-CP-009, PA-SB-006, PA-SG-002 | PA-CP-009, PA-SB-006, PA-SG-002 | —
Q43 | PA-SB-007 | PA-MC-012, PA-WG-003, PA-SG-006 | PA-SB-007, PA-MC-003, PA-DB-002 | PA-MC-003, PA-SB-005, PA-SB-007 | PA-MC-003, PA-SB-005, PA-SB-007 | —
Q44 | PA-SB-012, PA-CE-013 | PA-MC-014, PA-SG-013, PA-CE-013 | PA-CE-013, PA-WG-016, PA-SG-009 | PA-CE-013, PA-CP-011, PA-SB-007 | PA-CE-013, PA-CP-011, PA-SB-007 | —
Q45 | PA-SB-013, PA-CE-006 | PA-SB-013, PA-CE-020, PA-DB-012 | PA-SB-013, PA-CE-020, PA-CE-013 | PA-SB-013, PA-CE-020, PA-CE-006 | PA-SB-013, PA-CE-020, PA-CE-006 | —
Q46 | PA-SB-014 | PA-SB-014, PA-CE-011, PA-DB-001 | PA-SB-014, PA-WG-016, PA-DB-002 | PA-SB-014, PA-CE-011, PA-SG-012 | PA-SB-014, PA-CE-011, PA-SG-012 | —
Q47 | PA-MC-002, PA-CP-002, PA-CE-004 | PA-CP-002, PA-CE-004, PA-SB-008 | PA-CE-004, PA-WG-007, PA-MC-001 | PA-CE-004, PA-CP-002, PA-SB-008 | PA-CE-004, PA-CP-002, PA-SB-008 | —
Q48 | PA-MC-003 | PA-MC-003, PA-MC-018, PA-CE-021 | PA-MC-003, PA-MC-006, PA-DB-009 | PA-MC-003, PA-MC-006, PA-CE-021 | PA-MC-003, PA-MC-006, PA-CE-021 | —
Q49 | PA-MC-004, PA-CP-014 | PA-CP-014, PA-CP-002, PA-WG-010 | PA-CE-019, PA-SB-014, PA-MC-004 | PA-MC-004, PA-SB-017, PA-WG-016 | PA-MC-004, PA-SB-017, PA-WG-016 | —
Q50 | PA-SG-014, PA-CP-013 | PA-SG-014, PA-CP-013, PA-CP-008 | PA-SG-014, PA-SB-005, PA-CP-013 | PA-SG-014, PA-CP-013, PA-CP-008 | PA-SG-014, PA-CP-013, PA-CP-008 | —
Q51 | PA-MC-009, PA-CP-010 | PA-MC-009, PA-CE-018, PA-CP-010 | PA-MC-009, PA-CP-010, PA-WG-016 | PA-MC-009, PA-CP-010, PA-CE-018 | PA-MC-009, PA-CP-010, PA-CE-018 | —
Q52 | PA-MC-013, PA-SG-004 | PA-MC-007, PA-CE-018, PA-SG-005 | PA-MC-013, PA-SG-013, PA-CP-010 | PA-SG-005, PA-DB-016, PA-MC-013 | PA-SG-005, PA-DB-016, PA-MC-013 | —
Q53 | PA-MC-014, PA-CE-021 | PA-MC-014, PA-SG-005, PA-SB-001 | PA-WG-017, PA-SB-001, PA-CE-008 | PA-SB-001, PA-WG-017, PA-CP-011 | PA-SB-001, PA-WG-017, PA-CP-011 | —
Q54 | PA-MC-018, PA-CE-018 | PA-CE-018, PA-WG-014, PA-DB-011 | PA-CE-018, PA-DB-010, PA-WG-014 | PA-CE-018, PA-WG-014, PA-DB-010 | PA-CE-018, PA-WG-014, PA-DB-010 | —
Q55 | PA-SG-001, PA-SG-008 | PA-DB-003, PA-SB-008, PA-SG-001 | PA-SB-008, PA-SG-006, PA-SG-008 | PA-SB-008, PA-SG-006, PA-SG-008 | PA-SB-008, PA-SG-006, PA-SG-008 | —
Q56 | PA-SG-005 | PA-SG-005, PA-CE-016, PA-SB-005 | PA-SG-005, PA-SB-005, PA-CE-011 | PA-SG-005, PA-SB-005, PA-SB-007 | PA-SG-005, PA-SB-005, PA-SB-007 | —
Q57 | PA-SG-006, PA-CE-005 | PA-CE-005, PA-SB-008, PA-MC-010 | PA-WG-004, PA-MC-009, PA-SG-002 | PA-CE-005, PA-CE-018, PA-SB-005 | PA-CE-005, PA-CE-018, PA-SB-005 | —
Q58 | PA-SG-009, PA-SG-011 | PA-SG-009, PA-CP-006, PA-WG-019 | PA-SG-009, PA-CE-013, PA-WG-013 | PA-SG-009, PA-CE-013, PA-CE-008 | PA-SG-009, PA-CE-013, PA-CE-008 | —
Q59 | PA-SG-012, PA-CE-017 | PA-CE-017, PA-SB-016, PA-SG-012 | PA-CE-017, PA-SB-014, PA-SG-012 | PA-CE-017, PA-SG-012, PA-SB-008 | PA-CE-017, PA-SG-012, PA-SB-008 | —
Q60 | PA-CP-011, PA-CE-012 | PA-CE-016, PA-CE-005, PA-SB-001 | PA-CP-011, PA-DB-003, PA-SB-005 | PA-CE-005, PA-CP-011, PA-CE-016 | PA-CE-005, PA-CP-011, PA-CE-016 | —

Complete snapshots for each K are in data/pa_retrieval_runs.json after local reproduction.
