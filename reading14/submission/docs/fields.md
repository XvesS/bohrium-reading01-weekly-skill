# Draft interface and output dictionary

The calling model supplies semantic interpretation; scripts perform reproducible checks. JSON strings are data, without Markdown formatting. Unknown bibliographic scalar fields use `not_reported`; unknown arrays are empty with a missing_source issue. Missing page/bbox is null, never an invented number. Case output_contract may require a different missing-value encoding; map explicitly.

## draft.json

```json
{
  "sources": [],
  "assertions": [{
    "key": "claim1",
    "subject": {"label": "compound A", "type": "compound", "aliases": []},
    "predicate": {"relation": "inhibits", "polarity": "positive", "direction": "subject_to_object"},
    "object": {"label": "enzyme B", "type": "protein", "aliases": []},
    "qualifiers": {"system": "in vitro"},
    "claim_text": "Compound A inhibits enzyme B in vitro.",
    "assertion_type": "direct_evidence",
    "falsification_test": "Under the reported in vitro conditions, enzyme B activity is not inhibited by compound A.",
    "confidence": {"level": "high", "basis": "Explicit direction and condition in the anchored sentence; no cross-figure inference."},
    "evidence": [{
      "source_id": "COPY_FROM_sources.json",
      "para_id": "COPY_FROM_paragraphs.jsonl",
      "quote": "compound A inhibits enzyme B in vitro",
      "role_surfaces": {"subject": ["compound A"], "predicate": ["inhibits"], "object": ["enzyme B"]},
      "qualifier_surfaces": {"system": ["in vitro"]},
      "voice": "active",
      "evidence_type": "direct",
      "rationale": null,
      "semantic_review": {"atomic": true, "entailed": true, "direction_checked": true, "scope_preserved": true, "minimal": true, "basis": "One inhibition relation; both entities and the experimental system are explicit; deleting any role-bearing clause loses support."}
    }]
  }],
  "coverage": {"complete": false, "scope": "requested results section", "reviewed_candidate_ids": [], "excluded": []},
  "links": [],
  "uncertainty": [],
  "change_records": []
}
```

This miniature example is fabricated **only to explain the interface**; it cannot pass span checks without matching real input. Do not use it as scientific evidence. `examples/` contains the real historical examples.

- `sources`: one metadata object per inventory `source_id`: title, authors (array of names), year, venue, identifiers (DOI/arXiv/PMID or archival identifier), version. Record `metadata_evidence` field → `{para_id,quote}` or `{case_pointer,reason}` when metadata comes from case fields; local source hash is always retained. A file hash identifies bytes, not publication version.
- `subject` / `object`: label/type required; id optional. Missing IDs are minted as `urn:entity:sha256:` of case-sensitive label+type. Explicit identifiers are preferred where supplied. `aliases` are exact source spellings with resolution rationale; never conflate entities merely because spellings match. `object` can be an array only when all objects share the exact relationship, scope and evidence.
- `predicate`: relation from active CV; polarity positive/negative/uncertain; direction `subject_to_object` or `symmetric` per definition. Positive `inhibits` means inhibition occurs; negative means inhibition does not occur. Do not invert inhibitory semantics twice.
- `qualifiers`: experiment conditions, population/species, dose/time, method, comparison metric/baseline, statistical/epistemic scope. Keep source units and precision. Source snippets for each must occur in each supporting evidence record; use a wider contiguous quote if required. If a multi-fragment inference is needed, mark indirect and expose limitations instead of falsifying a single-fragment certificate.
- `assertion_type`: `direct_evidence`, `inferred`, `not_assertable`. Confidence is high/medium/low with a specific basis, not a calibrated probability. No evidence means low confidence and insufficient.
- `evidence`: source/paragraph IDs, literal quote, three role surface arrays, qualifier surfaces, voice, direct/indirect and inference rationale. `location` is copied from intake. Optional figure detail requires `figure_or_table_id` plus `caption_id`, or row+column; `figure_locator_review` records actual source confirmation. Parent paragraph bounding box is explicitly not a glyph-tight evidence box.
- `semantic_review`: five booleans plus specific basis; a false/absent review fails QC. `nominal` voice supports numeric table/nominal statements after explicit direction review, not an excuse for passive inversion.
- `coverage.excluded`: `[{"candidate_id":"...","reason":"heading, no scientific proposition"}]`; a candidate marked reviewed means the calling agent inspected it. The script checks coverage accounting, not whether the agent actually read it.
- `links`: `[{"from":"claim1","to":"claim2","relation":"causes","basis":"explicit causal connective and supporting paragraph IDs"}]`. Allowed relations: causes, specializes, generalized_by. Never infer causality from co-occurrence. Opposite polarities get automatic conflicts_with links.

## Identity and common output

`assert_id = np_uri + #a1`; evidence IDs are `#ev1...` sorted by canonical content. Each atomic claim has its own nanopublication. `np_uri` hashes factual assertion plus sorted provenance including source hash/version. `identity_payload` exposes exactly what was hashed for audit. It omits wall-clock time, review flags, and claim paraphrase. These URNs are local content identifiers, **not** Trusty URIs or server registrations. Merging new evidence deliberately changes np_uri; the semantic deduplication key remains separately reproducible.

`publication_info` includes source metadata and extractor version/creator/extracted_at. The true extraction timestamp is checkpointed once in work/run_state.json; repeat exports from the same input state are byte stable. A fresh run has a new timestamp; its identity-bearing content and identifiers remain stable. It would be dishonest to promise identical fresh-run bytes while also recording a new wall clock time.

## Contract adapter

Recognizes JSON Schema and explicit fields/required_fields lists/dictionaries. Local JSON Schema refs are supported; remote refs are rejected offline. Preinstalled jsonschema validates full supported schemas; the stdlib fallback refuses unknown schema keywords instead of silently accepting them. Plain field-name contracts only validate presence and any declared types, not undeclared constraints.

Exact common fields are mapped directly, with assertion→assertions, provenance→evidence and pubinfo→publication_info aliases. Unknown fields fail until explicitly mapped. For example:

```json
{"/nanopublication/assertion":"/assertions","/nanopublication/provenance":"/evidence","/nanopublication/publication_info":"/publication_info"}
```

Run with `--mapping /app/work/mapping.json`. JSON pointers can read list indexes; destinations build object paths. Fields requiring new semantics must be source-derived by the host agent and implemented in a local adapter; a guessed empty value is not compliance. `result.json` preserves status/evidence/uncertainty/change records when the contract allows extras. If an authoritative closed schema forbids these top-level names, map them to its declared paths where available; their full common representation always remains in canonical.json. The exported mapping.json lets validate.py regenerate and compare the contract-facing result, catching lost or altered scientific payloads.

Five-line downstream parser (UTF-8, no cleanup):

```python
import json
from pathlib import Path
root = Path('/app/output')
claims = [json.loads(line) for line in (root/'assertions.jsonl').read_text(encoding='utf-8').splitlines()]
assert all(c['assert_id'] and c['evidence_ids'] for c in claims)
```
