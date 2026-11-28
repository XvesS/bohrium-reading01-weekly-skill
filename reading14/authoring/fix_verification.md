# Focused final fix verification

Reviewed 2026-11-28. **PASS: no material finding in either assigned fix.** Both failures recorded in `authoring/acceptance_review.md` are resolved in the inspected implementation. This review left source and tests unchanged and made no network requests.

## Contract reference siblings

Inspected `submission/scripts/contracts.py:84`–98. After validating the referenced target, the fallback now validates sibling constraints for Draft 2019-09, Draft 2020-12, and the default dialect. Its legacy-draft branch preserves the earlier drafts' ignored-sibling behavior.

- The original missing-`payload` reproduction now rejects the invalid value and accepts a value containing `payload`.
- Independently forced public `validate()` through its `ImportError` fallback: 15 assertions passed across Draft 2020-12, 2019-09, 07, 06, 04, and an undeclared dialect. Checks also covered nested reference siblings and conservative rejection of an unsupported sibling keyword.
- The added regression at `authoring/test_core.py:92` covers the original failure directly. The independent public-path checks address its omission of an explicitly forced missing-`jsonschema` environment.

## Private credential accumulation

Inspected `submission/scripts/intake.py:230`–248 and `submission/scripts/intake.py:756`–767. Physical-path deduplication retains unique supplied credentials in memory; preparation then carries those candidates into the existing content-identity merge and extraction loop.

- The original same-path wrong-then-correct reproduction now attempts both credentials and produces paragraphs.
- Four independent mocked-extractor scenarios passed: repeated credential deduplication; correct-first ordering and early success; a passwordless reference followed by supplied candidates; and same-path accumulation combined with a later identical-content physical file.
- Each scenario retained every declared reference, emitted one source for identical content, produced extracted paragraphs, and contained none of the supplied credential strings in any generated work file.
- The added regression at `authoring/test_intake.py:176` passes. These tests isolate credential propagation with a mocked extractor; they do not claim new verification of encrypted-PDF parser implementations.

## Required suites

- `python authoring/test_core.py`: **26 tests passed**.
- `python authoring/test_intake.py`: **5 tests passed**.

No concrete regression or remaining omission was confirmed within these two fixes. Review scope deliberately excludes broader features already independently reviewed.
