"""Standalone Vietnamese syntax experiment; no API, DB writes or serving changes."""

import argparse
import json
import time
from pathlib import Path

import numpy as np
import stanza
import torch

from image_search.planner.syntax_experiment import attach, lexical_mentions


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--models", default="var/models/stanza")
    p.add_argument("--artifact", default="var/verification/planner-cause-q0307/artifact.json")
    args = p.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(4)
    started = time.perf_counter()
    nlp = stanza.Pipeline(
        "vi",
        dir=args.models,
        package="default_fast",
        processors="tokenize,pos,lemma,depparse",
        lemma_use_identity=True,
        use_gpu=False,
        download_method=None,
        verbose=False,
    )
    startup = time.perf_counter() - started
    nlp("Ảnh cổng trắng.")
    artifact = json.load(open(args.artifact))
    gold = {
        r["query_id"]: r
        for r in map(json.loads, open("tests/fixtures/dependency-attachments.jsonl"))
    }
    rows = []
    for q in map(json.loads, open("var/benchmark-v2-completed-v1/queries.jsonl")):
        if q["split"] != "dev" or q["type"] != "multi-hop":
            continue
        started = time.perf_counter()
        doc = nlp(q["text"])
        ms = (time.perf_counter() - started) * 1000
        sentences = [
            [
                {"id": w.id, "text": w.text, "head": w.head, "deprel": w.deprel, "upos": w.upos}
                for w in s.words
            ]
            for s in doc.sentences
        ]
        checks = []
        annotation = gold.get(q["query_id"])
        if annotation and len(sentences) == 1:
            for modifier, owner in annotation["attachments"]:
                predicted = attach(sentences[0], modifier, annotation["subjects"])
                checks.append(
                    {
                        "modifier": modifier,
                        "expected": owner,
                        "predicted": predicted,
                        "correct": predicted == owner,
                    }
                )
        rows.append(
            {
                "query_id": q["query_id"],
                "text": q["text"],
                "parser_ms": ms,
                "sentences": sentences,
                "mentions": [lexical_mentions(s, artifact) for s in sentences],
                "attachment_checks": checks,
            }
        )
    checks = [c for r in rows for c in r["attachment_checks"]]
    report = {
        "queries": len(rows),
        "startup_seconds": startup,
        "paid_calls": 0,
        "attachment_checks": len(checks),
        "correct": sum(c["correct"] for c in checks),
        "annotated_queries": len(gold),
        "parser_ms": {
            f"p{k}": float(np.percentile([r["parser_ms"] for r in rows], k)) for k in (50, 90, 95)
        },
        "limitations": [
            "Attachment gold supplies subject mentions: not end-to-end extraction accuracy.",
            "No typed schema/path resolution yet; mentions use exact aliases.",
            "No image retrieval measured. Dev-only exploratory experiment.",
        ],
    }
    (args.output_dir / "results.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    )
    (args.output_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
