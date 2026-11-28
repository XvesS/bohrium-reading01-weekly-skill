# Example bundle

The `examples/` folder contains an agent-annotated and reviewed illustration of the requested assertion schema. It is not an official benchmark, test set, hidden test, or a formal evaluation case. The 20 items are direct, falsifiable claims from selected passages of Mendel's historical report; they do not represent a modern reanalysis of the reported experiments.

The source is Gregor Mendel's 1866 article, excerpted from William Bateson's revised 1902 Royal Horticultural Society English translation in *Mendel's Principles of Heredity: A Defence* (pp. 40–95). The bundled `source.txt` contains the title, original year, translated edition/version, and the quoted passages. `metadata.json` records the source links and public-domain evidence. The source is the 1902 English text, not the 2016 translation.

Run `python reading14/submission/examples/prepare.py` from the repository root to invoke `scripts/intake.py` and bind source and paragraph IDs. In an installed, read-only Skill directory, write the generated draft to the writable work area with `python /skills/weekly-skill/examples/prepare.py --draft-out /app/work/example/draft.json`. The draft preserves source wording and scope, gives each claim a proposed falsifier and confidence rationale, and marks all candidates from the stated excerpt as reviewed. Its scope is limited to this excerpt, not the full paper.

Bibliographic locators in `20_assertions.md` refer to the printed pages and section headings in the 1902 volume. Runtime evidence uses the local paragraph IDs generated from `source.txt`, with the exact quoted span retained in the draft. The transcription omits Gutenberg underscore markers used only to denote italics; the quoted wording is unchanged.
