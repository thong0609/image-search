"""Paper §6 evaluation against annotated interpretations (gold triples, target, places).

TP: an executed query whose target is right and whose every triple is right.
FP: an executed query with a wrong target or at least one wrong triple.
FN: no query with a triple, or a query that retrieves nothing.
Triples compare endpoints by contained words (diacritics folded) and relation groups,
direction ignored; containment groups LOCATED_IN/HAS_PART and ON/ABOVE are compatible.
"""

from image_search.planner.paper.places import fold, normalized

COMPATIBLE = [{"LOCATED_IN", "HAS_PART"}, {"ON", "ABOVE"}]
FAILED_MODES = {"unresolved", "empty", "no_relation", "error"}


def words(text):
    return fold(normalized(text)).split()


def same_endpoint(generated, gold):
    a, b = words(generated), words(gold)
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return bool(short) and any(long[i : i + len(short)] == short for i in range(len(long)))


def compatible(groups, gold_group):
    return gold_group in groups or any(gold_group in c and c & set(groups) for c in COMPATIBLE)


def matches(pair, triple):
    a, relation, b = triple
    ends = (pair["source"], pair["target"])
    forward = same_endpoint(ends[0], a) and same_endpoint(ends[1], b)
    backward = same_endpoint(ends[0], b) and same_endpoint(ends[1], a)
    return (forward or backward) and compatible(pair["groups"], relation)


def score(trace, gold):
    stages = trace.get("stages", {})
    generated = stages.get("selected_pairs", []) if trace.get("mode") not in FAILED_MODES else []
    entities = [m["text"] for m in stages.get("extraction", {}).get("entities", [])]
    targets = [entities[i] for i in stages.get("targets", []) if i < len(entities)]
    correct = [p for p in generated if any(matches(p, t) for t in gold["triples"])]
    found = [t for t in gold["triples"] if any(matches(p, t) for p in generated)]
    target_ok = bool(targets) and all(
        any(same_endpoint(t, g) for g in gold["target"]) for t in targets
    )
    places = {fold(normalized(x["key"])) for x in stages.get("locations", [])}
    if not generated:
        outcome = "FN"
    elif target_ok and len(correct) == len(generated):
        outcome = "TP"
    else:
        outcome = "FP"
    return dict(
        outcome=outcome,
        generated=len(generated),
        correct=len(correct),
        gold=len(gold["triples"]),
        found=len(found),
        target_ok=target_ok,
        places_gold=len(gold["places"]),
        places_found=sum(fold(normalized(p)) in places for p in gold["places"]),
    )


def summarize(scores):
    count = {k: sum(s["outcome"] == k for s in scores) for k in ("TP", "FP", "FN")}
    precision = count["TP"] / (count["TP"] + count["FP"]) if count["TP"] + count["FP"] else 0.0
    recall = count["TP"] / (count["TP"] + count["FN"]) if count["TP"] + count["FN"] else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    generated = sum(s["generated"] for s in scores)
    gold = sum(s["gold"] for s in scores)
    places = sum(s["places_gold"] for s in scores)
    return dict(
        queries=len(scores),
        **count,
        precision=precision,
        recall=recall,
        f1=f1,
        triple_precision=sum(s["correct"] for s in scores) / generated if generated else 0.0,
        triple_recall=sum(s["found"] for s in scores) / gold if gold else 0.0,
        target_accuracy=sum(s["target_ok"] for s in scores) / len(scores) if scores else 0.0,
        place_recall=sum(s["places_found"] for s in scores) / places if places else 0.0,
    )
