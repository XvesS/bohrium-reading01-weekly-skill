"""Bind the reviewed example assertions to the exact local intake IDs."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
INTAKE = ROOT / "scripts" / "intake.py"


def ent(label, kind, *aliases):
    return {"label": label, "type": kind, "aliases": list(aliases)}


def assertion(key, subject, relation, obj, claim, quote, roles, basis, falsifier,
              qualifiers=None, qualifier_surfaces=None, voice="active", polarity="positive"):
    return {
        "key": key,
        "subject": subject,
        "predicate": {"relation": relation, "polarity": polarity,
        "direction": "symmetric" if relation in ("resembles", "associated_with") else "subject_to_object"},
        "object": obj,
        "qualifiers": qualifiers or {},
        "claim_text": claim,
        "assertion_type": "direct_evidence",
        "falsification_test": falsifier,
        "confidence": {"level": "high", "basis": basis},
        "evidence": [{
            "source_id": "",
            "para_id": "",
            "quote": quote,
            "role_surfaces": roles,
            "qualifier_surfaces": qualifier_surfaces or {},
            "evidence_type": "direct",
            "rationale": None,
            "voice": voice,
            "semantic_review": {
                "atomic": True, "entailed": True, "direction_checked": True,
                "scope_preserved": True, "minimal": True, "basis": basis
            }
        }]
    }


CLAIMS = [
    assertion("a01", ent("Experiment 2 plant sample", "experimental_sample", "258 plants"), "measured_as",
        ent("8,023 seeds", "seed_count"),
        "Experiment 2 involved 258 plants, which yielded 8,023 seeds.",
        "258 plants yielded 8,023 seeds",
        {"subject": ["258 plants"], "predicate": ["yielded"], "object": ["8,023 seeds"]},
        "The source directly reports the plant count and resulting seed count for Experiment 2.",
        "The Experiment 2 paragraph reports a different plant sample size or seed count.", voice="active"),
    assertion("a02", ent("Experiment 1 seed sample", "experimental_sample", "Expt. 1. Form of seed"), "measured_as",
        ent("7,324 seeds", "seed_count"),
        "Experiment 1 reported 7,324 seeds from 253 hybrids during the second trial year.",
        "Expt. 1. Form of seed.--From 253 hybrids 7,324 seeds were obtained in the second trial year.",
        {"subject": ["Expt. 1. Form of seed"], "predicate": ["were obtained"], "object": ["7,324 seeds"]},
        "The source directly reports the seed count, hybrid sample and trial year for Experiment 1.",
        "The Experiment 1 paragraph reports another seed count, sample size or trial year.",
        {"sample": "253 hybrids", "trial_time": "second trial year"},
        {"sample": ["253 hybrids"], "trial_time": ["second trial year"]}, voice="nominal"),
    assertion("a03", ent("white seed-coat colour", "seed_coat_phenotype", "white", "colour of the seed-coat"), "associated_with",
        ent("white flowers", "flower_phenotype"),
        "White seed-coat colour is correlated with white flowers in the described pea forms.",
        "difference in the colour of the seed-coat. This is either white, with which character white flowers are constantly correlated",
        {"subject": ["colour of the seed-coat", "white"], "predicate": ["correlated"], "object": ["white flowers"]},
        "Mendel explicitly calls the white seed-coat character correlated with white flowers; no causal direction is inferred.",
        "The quoted passage denies or omits the stated correlation.", voice="symmetric"),
    assertion("a04", ent("ripe pea seeds", "plant_organ", "ripe seeds"), "has_property",
        [ent("round or roundish seed form", "seed_shape", "round or roundish"),
         ent("irregularly angular and deeply wrinkled seed form", "seed_shape", "irregularly angular and deeply wrinkled")],
        "Mendel describes ripe pea seeds as round or roundish, or irregularly angular and deeply wrinkled.",
        "difference in the form of the ripe seeds. These are either round or roundish, the wrinkling, when such occurs on the surface, being always only shallow; or they are irregularly angular and deeply wrinkled (P. quadratum).",
        {"subject": ["ripe seeds"], "predicate": ["are"], "object": ["round or roundish", "irregularly angular and deeply wrinkled"]},
        "The passage names both seed-form alternatives and bounds the shallow surface wrinkling description.",
        "The source lists a different pair of ripe-seed forms.",
        {"surface_wrinkling": "when such occurs on the surface, being always only shallow", "object_logic": "either/or alternatives"},
        {"surface_wrinkling": ["when such occurs on the surface", "always only shallow"], "object_logic": ["either", "or"]}, voice="nominal"),
    assertion("a05", ent("albumen of ripe pea seeds", "seed_component", "The albumen of the ripe seeds"), "has_property",
        [ent("pale yellow albumen", "seed_colour", "pale yellow"),
         ent("bright yellow or orange-coloured albumen", "seed_colour", "bright yellow and orange coloured"),
         ent("green-tinted albumen", "seed_colour", "more or less intense green tint")],
        "Mendel describes ripe-seed albumen as pale yellow, bright yellow or orange-coloured, or green-tinted.",
        "The albumen of the ripe seeds is either pale yellow, bright yellow and orange coloured, or it possesses a more or less intense green tint.",
        {"subject": ["The albumen of the ripe seeds"], "predicate": ["is"], "object": ["pale yellow", "bright yellow and orange coloured", "more or less intense green tint"]},
        "The sentence lists the source's albumen colour alternatives without adding a mechanism.",
        "The source names a different set of ripe-seed albumen colours.",
        {"object_logic": "either/or alternatives"}, {"object_logic": ["either", "or"]}, voice="nominal"),
    assertion("a06", ent("ripe pea pods", "plant_organ", "ripe pods"), "has_property",
        [ent("simply inflated pod form", "pod_phenotype", "simply inflated"),
         ent("deeply constricted and wrinkled pod form", "pod_phenotype", "deeply constricted between the seeds and more or less wrinkled")],
        "Mendel describes ripe pods as simply inflated without local contractions, or deeply constricted between seeds and more or less wrinkled.",
        "difference in the form of the ripe pods. These are either simply inflated, never contracted in places; or they are deeply constricted between the seeds and more or less wrinkled (P. saccharatum).",
        {"subject": ["ripe pods"], "predicate": ["are"], "object": ["simply inflated", "deeply constricted between the seeds and more or less wrinkled"]},
        "The source gives two ripe-pod forms and specifies the contraction/wrinkling details.",
        "The source describes a different pod form or does not give these alternatives.",
        {"inflated_form": "never contracted in places", "constricted_form": "more or less wrinkled", "object_logic": "either/or alternatives"},
        {"inflated_form": ["never contracted in places"], "constricted_form": ["more or less wrinkled"], "object_logic": ["either", "or"]}, voice="nominal"),
    assertion("a07", ent("unripe pea pods", "plant_organ", "unripe pods"), "has_property",
        [ent("green unripe-pod colour", "pod_colour", "light to dark green"), ent("yellow unripe-pod colour", "pod_colour", "vividly yellow")],
        "Mendel describes the unripe pods in the selected forms as light-to-dark green or vividly yellow.",
        "difference in the colour of the unripe pods. They are either light to dark green, or vividly yellow",
        {"subject": ["unripe pods"], "predicate": ["are"], "object": ["light to dark green", "vividly yellow"]},
        "The quoted sentence identifies the two reported unripe-pod colour alternatives.",
        "The source gives a different colour alternative for unripe pods.",
        {"object_logic": "either/or alternatives"}, {"object_logic": ["either", "or"]}, voice="nominal"),
    assertion("a08", ent("position of the flowers", "flower_position", "position of flowers"), "has_property",
        [ent("axial flower position", "flower_position", "axial"), ent("terminal flower position", "flower_position", "terminal")],
        "Mendel describes pea flowers as axial along the main stem or terminal near the stem top.",
        "difference in the position of the flowers. They are either axial, that is, distributed along the main stem; or they are terminal, that is, bunched at the top of the stem and arranged almost in a false umbel",
        {"subject": ["position of the flowers"], "predicate": ["are"], "object": ["axial", "terminal"]},
        "The passage identifies axial and terminal positions and explains their placement.",
        "The source does not describe axial and terminal flower positions.",
        {"axial_definition": "distributed along the main stem", "terminal_definition": "bunched at the top of the stem and arranged almost in a false umbel", "object_logic": "either/or alternatives"},
        {"axial_definition": ["distributed along the main stem"], "terminal_definition": ["bunched at the top of the stem", "arranged almost in a false umbel"], "object_logic": ["either", "or"]}, voice="nominal"),
    assertion("a09", ent("pea-hybrid character", "hybrid_phenotype", "the hybrid-character"), "resembles",
        ent("one parental form", "parental_phenotype", "one of the parental forms"),
        "In each of Mendel's seven pea crosses, the hybrid character resembled one parental form closely enough that the other was unobservable or uncertain.",
        "In the case of each of the seven crosses the hybrid-character resembles[32] that of one of the parental forms so closely that the other either escapes observation completely or cannot be detected with certainty.",
        {"subject": ["the hybrid-character"], "predicate": ["resembles"], "object": ["one of the parental forms"]},
        "The source explicitly compares the hybrid character with one parental form in each of seven crosses and states the observation limit.",
        "A reported cross shows the hybrid character did not resemble one parental form, or the passage excludes one of the seven crosses.",
        {"cross_scope": "each of the seven crosses", "observation_limit": "the other either escapes observation completely or cannot be detected with certainty"},
        {"cross_scope": ["each of the seven crosses"], "observation_limit": ["the other either escapes observation completely or cannot be detected with certainty"]}, voice="symmetric"),
    assertion("a10", ent("dominant-character parental role", "cross_condition", "whether the dominant character belong to the seed-bearer or to the pollen parent"), "has_property",
        ent("immaterial to the hybrid form", "cross_outcome_property", "perfectly immaterial"),
        "Mendel reports that parental assignment was immaterial and the hybrid form remained identical whether the dominant character belonged to the seed-bearer or pollen parent.",
        "it is perfectly immaterial whether the dominant character belong to the seed-bearer or to the pollen parent; the form of the hybrid remains identical in both cases.",
        {"subject": ["whether the dominant character belong to the seed-bearer or to the pollen parent"], "predicate": ["is"], "object": ["perfectly immaterial"]},
        "The sentence explicitly calls the choice between the seed-bearer and pollen parent immaterial.",
        "Mendel says the parental role changes the hybrid form or is consequential.",
        {"parental_role_comparison": "whether the dominant character belong to the seed-bearer or to the pollen parent", "hybrid_form_outcome": "the form of the hybrid remains identical in both cases"},
        {"parental_role_comparison": ["whether the dominant character belong to the seed-bearer or to the pollen parent"], "hybrid_form_outcome": ["the form of the hybrid remains identical in both cases"]}, voice="nominal"),
    assertion("a11", ent("pea varieties in Mendel's trial", "experimental_group", "varieties of Peas"), "has_property",
        ent("two-year trial", "trial_duration", "a two years’ trial"),
        "Thirty-four more or less distinct pea varieties were subjected to a two-year trial.",
        "In all, thirty-four more or less distinct varieties of Peas were obtained from several seedsmen and subjected to a two years’ trial.",
        {"subject": ["varieties of Peas"], "predicate": ["were"], "object": ["a two years’ trial"]},
        "The source gives the count and explicitly states that those pea varieties underwent a two-year trial.",
        "The passage gives a different count or trial duration for these varieties.",
        {"variety_count": "thirty-four more or less distinct varieties"},
        {"variety_count": ["thirty-four more or less distinct varieties"]}, voice="nominal"),
    assertion("a12", ent("fertilisation-selected pea varieties", "experimental_group", "twenty-two of these"), "has_property",
        ent("selected for fertilisation", "experimental_use", "For fertilisation"),
        "Twenty-two of the pea varieties were selected for fertilisation.",
        "For fertilisation twenty-two of these were selected",
        {"subject": ["twenty-two of these"], "predicate": ["were selected"], "object": ["For fertilisation"]},
        "The source says twenty-two of the previously described varieties were selected for fertilisation.",
        "The source gives a number other than twenty-two or says those varieties were not selected.",
        {"selection_count": "twenty-two"}, {"selection_count": ["twenty-two"]}, voice="nominal"),
    assertion("a13", ent("dominant/recessive character distribution in the generation described in the passage", "inheritance_distribution", "dominant characters", "the dominant characters", "recessive ones", "the recessive ones"), "measured_as",
        ent("three-to-one average proportion", "trait_ratio", "three to one"),
        "For the generation described in the passage, dominant and recessive characters reappeared in an average proportion of three to one.",
        "In this generation there reappear, together with the dominant characters, also the recessive ones with their full peculiarities, and this occurs in the definitely expressed average proportion of three to one",
        {"subject": ["the dominant characters", "the recessive ones"], "predicate": ["occurs"], "object": ["three to one"]},
        "The source directly reports the average proportion in the same sentence that names both dominant and recessive forms.",
        "The reported average proportion is not three to one or the passage does not concern this generation.",
        {"generation": "In this generation"}, {"generation": ["In this generation"]}, voice="nominal"),
    assertion("a14", ent("Experiment 1 seed-form ratio", "experimental_measure", "Expt. 1. Form of seed"), "measured_as",
        ent("2.96 to 1", "trait_ratio", "2·96 to 1"),
        "Experiment 1 reported a round/roundish-to-angular/wrinkled seed ratio of 2.96 to 1 from 7,324 seeds produced by 253 hybrids in the second trial year.",
        "Expt. 1. Form of seed.--From 253 hybrids 7,324 seeds were obtained in the second trial year. Among them were 5,474 round or roundish ones and 1,850 angular wrinkled ones. Therefrom the ratio 2·96 to 1 is deduced.",
        {"subject": ["Expt. 1. Form of seed"], "predicate": ["ratio"], "object": ["2·96 to 1"]},
        "The quoted paragraph identifies the experiment, sample, two compared seed forms, trial year and reported ratio.",
        "The cited seed-form experiment reports a different sample, comparator groups or ratio.",
        {"sample": "253 hybrids 7,324 seeds", "trial_time": "second trial year", "comparator_counts": "5,474 round or roundish ones and 1,850 angular wrinkled ones"},
        {"sample": ["253 hybrids", "7,324 seeds"], "trial_time": ["second trial year"], "comparator_counts": ["5,474 round or roundish ones", "1,850 angular wrinkled ones"]}, voice="nominal"),
    assertion("a15", ent("Experiment 2 albumen-colour ratio", "experimental_measure", "Expt. 2. Colour of albumen"), "measured_as",
        ent("3.01 to 1", "trait_ratio", "3·01 to 1"),
        "Experiment 2 reported a yellow-to-green albumen ratio of 3.01 to 1 from 8,023 seeds yielded by 258 plants.",
        "Expt. 2. Colour of albumen.--258 plants yielded 8,023 seeds, 6,022 yellow, and 2,001 green; their ratio, therefore, is as 3·01 to 1.",
        {"subject": ["Expt. 2. Colour of albumen"], "predicate": ["ratio"], "object": ["3·01 to 1"]},
        "The paragraph names Experiment 2, its plant and seed counts, yellow/green comparator counts and ratio.",
        "The cited albumen-colour experiment reports another sample, comparator groups or ratio.",
        {"sample": "258 plants yielded 8,023 seeds", "comparator_counts": "6,022 yellow, and 2,001 green"},
        {"sample": ["258 plants", "8,023 seeds"], "comparator_counts": ["6,022 yellow", "2,001 green"]}, voice="nominal"),
    assertion("a16", ent("Experiment 3 seed-coat/flower ratio", "experimental_measure", "Expt. 3. Colour of the seed-coats"), "measured_as",
        ent("3.15 to 1", "trait_ratio", "3·15 to 1"),
        "Experiment 3 reported a violet-red-flower/grey-brown-coat to white-flower/white-coat ratio of 3.15 to 1 among 929 plants.",
        "Expt. 3. Colour of the seed-coats.--Among 929 plants 705 bore violet-red flowers and grey-brown seed-coats; 224 had white flowers and white seed-coats, giving the proportion 3·15 to 1.",
        {"subject": ["Expt. 3. Colour of the seed-coats"], "predicate": ["giving the proportion"], "object": ["3·15 to 1"]},
        "The paragraph names the sample and both flower/seed-coat groups before reporting the ratio.",
        "The cited seed-coat experiment reports different groups or a different proportion.",
        {"sample": "929 plants", "comparator_counts": "705 bore violet-red flowers and grey-brown seed-coats; 224 had white flowers and white seed-coats"},
        {"sample": ["929 plants"], "comparator_counts": ["705 bore violet-red flowers and grey-brown seed-coats", "224 had white flowers and white seed-coats"]}, voice="nominal"),
    assertion("a17", ent("Experiment 4 pod-form ratio", "experimental_measure", "Expt. 4. Form of pods"), "measured_as",
        ent("2.95 to 1", "trait_ratio", "2·95 to 1"),
        "Experiment 4 reported a simply-inflated-to-constricted pod ratio of 2.95 to 1 among 1,181 plants.",
        "Expt. 4. Form of pods.--Of 1,181 plants 882 had them simply inflated, and in 299 they were constricted. Resulting ratio, 2·95 to 1.",
        {"subject": ["Expt. 4. Form of pods"], "predicate": ["Resulting ratio"], "object": ["2·95 to 1"]},
        "The paragraph identifies the sample, inflated/constricted comparator counts and resulting ratio.",
        "The cited pod-form experiment reports a different sample, counts or ratio.",
        {"sample": "1,181 plants", "comparator_counts": "882 had them simply inflated, and in 299 they were constricted"},
        {"sample": ["1,181 plants"], "comparator_counts": ["882 had them simply inflated", "in 299 they were constricted"]}, voice="nominal"),
    assertion("a18", ent("Experiment 5 unripe-pod colour ratio", "experimental_measure", "Expt. 5. Colour of the unripe pods"), "measured_as",
        ent("2.82 to 1", "trait_ratio", "2·82 to 1"),
        "Experiment 5 reported a green-to-yellow unripe-pod ratio of 2.82 to 1 among 580 trial plants.",
        "Expt. 5. Colour of the unripe pods.--The number of trial plants was 580, of which 428 had green pods and 152 yellow ones. Consequently these stand in the ratio 2·82 to 1.",
        {"subject": ["Expt. 5. Colour of the unripe pods"], "predicate": ["ratio"], "object": ["2·82 to 1"]},
        "The paragraph identifies the trial sample, green/yellow comparator counts and reported ratio.",
        "The cited unripe-pod experiment reports a different sample, counts or ratio.",
        {"sample": "number of trial plants was 580", "comparator_counts": "428 had green pods and 152 yellow ones"},
        {"sample": ["trial plants was 580"], "comparator_counts": ["428 had green pods", "152 yellow ones"]}, voice="nominal"),
    assertion("a19", ent("Experiment 6 flower-position ratio", "experimental_measure", "Expt. 6. Position of flowers"), "measured_as",
        ent("3.14 to 1", "trait_ratio", "3·14 to 1"),
        "Experiment 6 reported an axial-to-terminal flower-position ratio of 3.14 to 1 among 858 cases.",
        "Expt. 6. Position of flowers.--Among 858 cases 651 blossoms were axial and 207 terminal. Ratio, 3·14 to 1.",
        {"subject": ["Expt. 6. Position of flowers"], "predicate": ["Ratio"], "object": ["3·14 to 1"]},
        "The paragraph identifies the cases, axial/terminal comparator counts and ratio.",
        "The cited flower-position experiment reports different counts or ratio.",
        {"sample": "858 cases", "comparator_counts": "651 blossoms were axial and 207 terminal"},
        {"sample": ["858 cases"], "comparator_counts": ["651 blossoms were axial", "207 terminal"]}, voice="nominal"),
    assertion("a20", ent("Experiment 7 stem-length ratio", "experimental_measure", "Expt. 7. Length of stem"), "measured_as",
        ent("2.84 to 1", "trait_ratio", "2·84 to 1"),
        "Experiment 7 reported a long-to-short stem ratio of 2.84 to 1 among 1,064 plants.",
        "Expt. 7. Length of stem.--Out of 1,064 plants, in 787 cases the stem was long, and in 277 short. Hence a mutual ratio of 2·84 to 1.",
        {"subject": ["Expt. 7. Length of stem"], "predicate": ["ratio"], "object": ["2·84 to 1"]},
        "The paragraph identifies the plant sample, long/short comparator counts and reported ratio.",
        "The cited stem-length experiment reports different counts or ratio.",
        {"sample": "1,064 plants", "comparator_counts": "787 cases the stem was long, and in 277 short"},
        {"sample": ["1,064 plants"], "comparator_counts": ["787 cases the stem was long", "in 277 short"]}, voice="nominal"),
]


def load_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main():
    with tempfile.TemporaryDirectory(prefix="mendel-example-intake-") as work_dir:
        subprocess.run([sys.executable, str(INTAKE), "--case", str(HERE / "case.json"),
                        "--work", work_dir], cwd=ROOT, check=True, capture_output=True, text=True)
        inventory = json.loads((Path(work_dir) / "sources.json").read_text(encoding="utf-8"))
        if len(inventory.get("sources", [])) != 1:
            raise RuntimeError("Expected exactly one bundled source file")
        source = inventory["sources"][0]
        paragraphs = [p for p in load_jsonl(Path(work_dir) / "paragraphs.jsonl") if p["source_id"] == source["source_id"]]
        candidates = [c for c in load_jsonl(Path(work_dir) / "candidates.jsonl") if c["source_id"] == source["source_id"]]
        from sys import path as python_path
        python_path.insert(0, str(INTAKE.parent))
        from core import normalize

        def bind(quote):
            matches = [p for p in paragraphs if normalize(quote) in normalize(p["text"])]
            if not matches:
                raise RuntimeError("No extracted paragraph contains quote: " + quote)
            return matches[0]["para_id"]

        meta_quotes = {
            "title": "Experiments in Plant-Hybridisation",
            "authors": "Gregor Mendel",
            "year": "published in 1866",
            "venue": "Verhandlungen des naturforschenden Vereines in Brünn, Abhandlungen, volume IV, pages 3–47",
            "version": "William Bateson, Royal Horticultural Society translation, revised in 1902",
            "identifiers": "Project Gutenberg eBook 69362"
        }
        metadata = {field: {"para_id": bind(quote), "quote": quote} for field, quote in meta_quotes.items()}
        draft = {
            "sources": [{
                "source_id": source["source_id"],
                "title": "Experiments in Plant-Hybridisation",
                "authors": ["Gregor Mendel"],
                "year": 1866,
                "venue": "Verhandlungen des naturforschenden Vereines in Brünn, Abhandlungen, IV, 3–47",
                "identifiers": ["Project Gutenberg eBook 69362", "https://doi.org/10.5962/bhl.title.61004"],
                "version": "1902 revised Royal Horticultural Society English translation by William Bateson in Mendel's Principles of Heredity: A Defence, pp. 40–95; excerpt transcribed by Classics Library",
                "metadata_evidence": metadata
            }],
            "assertions": CLAIMS,
            "coverage": {"complete": True,
                         "scope": "All candidate passages in the selected source excerpt were reviewed; the examples do not claim coverage of the full 1866 article.",
                         "reviewed_candidate_ids": [c["candidate_id"] for c in candidates],
                         "excluded": []},
            "links": [],
            "change_records": [{"action": "author_review",
                                "reason": "Twenty source-grounded examples were agent-annotated with falsifiers and confidence rationales, and reviewed against the quoted 1902 text."}]
        }
        for item in draft["assertions"]:
            item["evidence"][0]["source_id"] = source["source_id"]
            item["evidence"][0]["para_id"] = bind(item["evidence"][0]["quote"])
        parser = argparse.ArgumentParser()
        parser.add_argument("--draft-out", default=str(HERE / "draft.json"), help="writable output JSON path")
        args = parser.parse_args()
        out = Path(args.draft_out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(draft, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        print(json.dumps({"draft": str(out), "source_id": source["source_id"],
                          "paragraphs": len(paragraphs), "candidates_reviewed": len(candidates),
                          "assertions": len(CLAIMS)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
