AVEN PERSONAS — DRAFT 0.3

Includes all 20 active personas, including P01, in personas/. Replace your prior draft persona files; avoid duplicate P01 files.

Implemented Part A: removed heading prefix; added synthetic first names; target_length is integer caller turns; numeric/null verbosity fields; explicit banned_terms lists; phase:null on every original turn row; ruler_values placeholders; Boolean commitment_allowed; version discrepancy tracked. All clinical parameters, prohibitions and original turn content are preserved.

THIS DOES NOT YET LENGTHEN THE CONVERSATIONS. The handoff assigns timing changes (Part B and Appendix A), ruler values (Part C), and clinical decisions (Part D) to Kay. Draft 0.3 retains 12–16 caller-turn plans and adds fields to support those decisions. No phase experiment, API calls or harness tests were run. Charles owns interim end_policy: aven and phase-mapping experiments.

Numeric bounds are populated only when specified. P03/P04/P17 have no stated numeric range; hard_max_words is null except P02=25. N03 may exceed its typical range after an accurate reflection; P05 may lengthen when arguing; P19’s range is pre-pivot only. These are not format errors. Do not invent hard limits.

commitment_allowed is true where the source permits a step/plan or conditional acceptance: P03/P04/P13/P16/N02/N03. Other values are false. These are draft summary interpretations for team review, not new clinical approval. Conditional prose always wins. P12’s verbal false-plan acceptance is not genuine commitment.

Banned terms preserve explicit lexical examples; broad vocabulary constraints stay in prohibitions. P02’s stress rule applies when unprompted; never use blanket substring rejection. P10 and P14 have empty literal lists because the source gives categories, not specific words.

Source version remains unresolved: earlier user confirmation said v2.1, 12 October; the handoff calls it v2.2. Original version metadata is retained and marked pending reconciliation.

P06/P09/P20 remain withdrawn; N01/N02/N03 are included. Detailed demographics remain deferred.

Validated locally: 20 unique IDs, JSON parsing, Boolean commitment values, numeric target lengths, null phase/ruler placeholders, exact preservation of original clinical parameter values/prohibitions/turn content. Not clinically approved or integration-tested.
