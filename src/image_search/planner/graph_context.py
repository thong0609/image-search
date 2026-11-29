"""Bounded, connected fact context ranked by query terms and source scopes."""

import math
from collections import Counter, defaultdict

from image_search.adapters.qdrant.metadata import name_key

STOP = set("anh hinh tim cho xem toi minh ban co cua o tai va voi mot nhung cac duoc".split())


def context(text, graph):
    artifact = graph.artifact
    nodes = {r["id"]: r for r in artifact["entities"]}
    relations = {r["id"]: r for r in graph.registry}
    query = set(name_key(text).split()) - STOP
    terms = {
        i: set(name_key(" ".join([n["name"], *n.get("aliases", [])])).split()) - STOP
        for i, n in nodes.items()
    }
    frequency = Counter(t for ts in terms.values() for t in ts)
    weights = {t: math.log(1 + len(nodes) / (1 + frequency[t])) for t in query}
    scores = {i: sum(weights[t] for t in query & ts) for i, ts in terms.items()}
    # Aggregate coverage per source entity: a rare action and a gate can be in separate photos.
    record_scope = {s["record_id"]: s["entity_id"] for s in artifact.get("sources", [])}
    scope_terms = defaultdict(set)
    for i, node in nodes.items():
        for rid in node.get("record_ids", []):
            if rid in record_scope:
                scope_terms[record_scope[rid]].update(terms[i] & query)
    scope_scores = {s: sum(weights[t] for t in ts) for s, ts in scope_terms.items()}
    top_scopes = {
        s
        for s in sorted(scope_scores, key=lambda s: (-scope_scores[s], s))[:4]
        if scope_scores[s] > 0
    }

    def rank(f):
        scopes = {record_scope.get(r) for r in f.get("record_ids", [])}
        return (
            bool(scopes & top_scopes),
            max((scope_scores.get(s, 0) for s in scopes), default=0),
            scores[f["source"]] + scores[f["target"]],
        )

    ranked = sorted(artifact["facts"], key=lambda f: (*(-float(v) for v in rank(f)), f["id"]))
    seeds = {i for i in sorted(nodes, key=lambda i: (-scores[i], i))[:12] if scores[i] > 0}
    selected, seen, frontier = [], set(), seeds
    for _ in range(3):
        neighbors = set()
        for fact in ranked:
            if fact["id"] in seen or not ({fact["source"], fact["target"]} & frontier):
                continue
            if len(selected) >= 64:
                break
            selected.append(fact)
            seen.add(fact["id"])
            neighbors.update((fact["source"], fact["target"]))
        frontier = neighbors - frontier
    ids = seeds | {f[k] for f in selected for k in ("source", "target")}
    predicates = {f["relation"] for f in selected}
    return {
        "names": [nodes[i]["name"] for i in sorted(ids)],
        "relations": [
            {"name": relations[i]["name"], "definition": relations[i]["definition"]}
            for i in sorted(predicates)
        ],
        "facts": [
            [
                nodes[f["source"]]["name"],
                relations[f["relation"]]["name"],
                nodes[f["target"]]["name"],
            ]
            for f in selected
        ],
        "partial_context": True,
    }
