# Reproducible extraction and QC rules

## One truth condition

Intake identifies paragraphs, sentences and clause candidates; the model reviews parent context. Split `A raises X and B lowers Y` into two claims. For `A lowers C because A inhibits B`, emit the inhibition and reduction claims, plus a causes edge only if the explicit causal connection is supported. `A inhibits B and C` may remain a coordinated object only with shared scope/evidence; otherwise split. Never interpret a conjunction inside a chemical name as a new proposition.

Replace pronoun subjects with resolved entities and literal aliases anchored in context. If resolution would require unreported knowledge, retain subject_ambiguous. Write one plausible falsifying observation for every claim; otherwise narrow the scope or classify not_assertable. `not significant` is not automatically `no effect`; preserve the statistical qualifier and avoid upgrading uncertain claims to strong negatives. Association is not causes. Past-tense experiment results are not universal statements.

## Minimum sufficient evidence certificate

The computable proxy requires source-verbatim surfaces for subject, predicate and each object, plus qualifiers. Role matching uses word boundaries for alphabetic text, exact substrings for CJK; `A` does not match `ATP`. Script matching is case sensitive. An alias must be declared on the relevant entity and justified by the reviewer. The certificate reports **lexical** coverage; role words alone cannot establish entailment.

Normalize NFC Unicode, collapse whitespace, remove soft hyphens and only alphabetic line-break hyphenation. Preserve ordinary hyphens/minus signs, numbers and case. Quote must be a contiguous normalized substring at the declared source+paragraph. Copied fragments from different paragraphs need separate evidence records. `paraphrased_or_absent` fails, even if semantically similar.

For each punctuation/conjunction-delimited clause, delete it and test whether every role, condition, modal cue and negative cue still occurs. A clause is mechanically removable if those anchors all survive. Minimality passes only with no removable clause **and** explicit semantic review of atomicity, entailment, direction, scope and minimality. This is clause-level local minimality, not proof of the globally shortest evidence span. In particular, role coverage can miss a necessary antecedent/comparator; the model must inspect parent context. The user-facing certificate reports its method and review status.

Scope cues in the source paragraph but absent from quote/qualifiers cause a conservative overbroad flag; resolve by widening evidence, narrowing claim, or explaining unresolved scope. Do not delete the source cue to get a pass. Unsupported OCR text is not automatically verified against the page image.

## QC categories and handling

| Category | Script checks / recorded basis | Disposition |
|---|---|---|
| overbroad | universal without qualifier; missing falsifier; compound discourse cue; unanchored qualifier; source scope lost | split/narrow/retain flag |
| insufficient | absent or changed quote; missing roles; entity/object not bound; removable clause; incomplete semantic review; figure/table locator incomplete; indirect chain absent | repair evidence or retain low-confidence result |
| relation_error | unknown relation; CV direction differs; cue absent; passive/active order contradicted; unsupported polarity/voice | re-read relation in source; no silent inversion |
| subject_ambiguous | pronoun/study/author subject; chosen entity not in declared role surfaces | resolve alias with evidence, otherwise retain |
| missing_source | source absent; paper/title/authors/year/version/identifier missing | not_reported plus explicit metadata gap |
| conflict | relation-local negative cue disagrees with positive assertion; same fact+qualifiers with opposite polarities | retain both, link conflicts_with |

The regex rules are conservative screening rules, with documented false-positive risk around complex negation, passive constructions, and unrelated paragraph scope. A nominal/table voice is allowed only with a recorded semantic direction review. QC pass is zero reported issues, not scientific certainty. Report the six category counts (five topic categories plus conflict), every issue's ID/reason, denominators, and exact rates. Missing rows never disappear from the denominator.

## Deduplication / canonicalization

Key = subject.id, relation, sorted object IDs, direction, polarity, canonical qualifiers. Merge identical claims while preserving every distinct evidence location. Qualifier differences stay separate. Specialization/generalization requires an explicit reviewed edge; never auto-generalize. For conflict detection remove polarity **from the comparison key**; keeping polarity in that key would make detecting opposite polarities impossible.

JSON keys sorted; NFC and whitespace normalized; object arrays sorted only in the semantic deduplication key; evidence lists sorted by canonical content; meaningful entity and unit case preserved. No automatic scientific rounding, dimensional unit conversion, or lowercasing gene symbols. Those transformations can merge different science; only perform a documented source-backed conversion before hashing when the contract demands it. Floating numbers reject NaN/infinity; negative zero normalizes to zero.

IDs are SHA-256 URNs, not signed nanopublications or Trusty URI claims. Timestamps are outside identity. A new evidence location changes nanopublication content and therefore ID; repeated identical extraction does not. Publication/source versions stay explicit. Runtime output includes a full reverse evidence link and enough copied source paragraphs for offline checks against the original source path/hash.
