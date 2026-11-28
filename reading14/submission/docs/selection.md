# Design choices and failure boundaries

Primary focus: auditable evidence sufficiency/minimality plus QC. Other capabilities support this focus; no claim of a full nanopublication publishing server.

| Decision | Alternatives considered | Chosen method and threshold | Failure handling |
|---|---|---|---|
| Atomicity | summarize paragraph; unrestricted LLM extraction; pre-split candidates | deterministic sentence/clause recall then one falsifier per semantic claim; independent conjuncts split | retain context; overbroad/not_assertable if no truth condition |
| Relations | free text; closed universal ontology; case CV + compact default | case vocabulary first; every relation has definition/direction/cues, unknowns not coerced | local documented extension or relation_error |
| Evidence | similarity threshold; sentence-only; exact spans | normalized contiguous match 100% per retained evidence; all three roles and qualifiers; no semantic similarity acceptance | paraphrase/absent marked insufficient; keep partial output |
| Minimality | word-count cutoff; whole paragraph; deletion certificate | zero removable role/scope-bearing clauses plus explicit semantic review | report removals and require re-review, not auto-trim causal/negative context |
| Identity | random UUID; SHA of full run including clock; Trusty implementation | SHA-256 of factual assertion+provenance, timestamp excluded, NFC and sorted keys | collision-resistant local URN; never claim network-resolvable Trusty URI |
| QC threshold | silently drop defects; composite grade; zero-issue pass | per-assertion zero-issue gate and per-category counts; empty denominator null | flagged assertions retained with evidence and handoff |
| RDF | unconditional triple for negative claims; stringified graph blobs | reified rdf:Statement with explicit polarity/qualifiers, three content graphs plus Head; expanded JSON-LD + full-IRI TriG | exact contract shapes may need adaptation; no remote context dependency |
| Dependency | download libraries at runtime; vendor large stack | stdlib core; only already available extraction and optional JSON Schema tools | unavailable parsing/OCR is honest partial/blocked |
| Scope and budget | one request per claim; huge final response | section batches with early exports; candidate accounting and two focused repair passes | reserve final 90 seconds, save all honest progress |

Real author checks are reproducible with the bundled tests and public-domain examples. They establish implementation properties, not benefit relative to the official baseline Agent. Relative scientific correctness, cost savings and official scores require the organizer's comparable three-case runs; no such numbers are invented here.
