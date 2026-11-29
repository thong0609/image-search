"""Experimental local graph evidence ranking; similarity never implies verification."""

import re
from collections import defaultdict
from dataclasses import dataclass

from image_search.adapters.qdrant.metadata import name_key
from image_search.planner.local_text import strip_request
from image_search.retrieval.keyword import keyword_search, prepare_bm25


@dataclass(frozen=True)
class LocalRequest:
    image_text: str
    scope_text: str | None
    split_confident: bool


def split_request(query):
    text, _ = strip_request(query)
    # Explicit described container: preserve the complete identifying clause.
    match = re.search(
        r"\s+(?:ở|tại|của|trong|thuộc|bên trong)\s+"
        r"((?:công viên|sở thú|nhà ga|khu chợ|chợ|nhà thờ|cửa hàng|bến xe|sân bay|"
        r"cửa khẩu|ngôi chùa|khu đền|khu lưu niệm)\b.*?\s+có\s+.+)$",
        text,
        re.I,
    )
    if match:
        return LocalRequest(text[: match.start()].strip(), match[1], True)
    return LocalRequest(text, None, False)


class LocalGraphRanker:
    def __init__(self, artifact):
        self.nodes = {n["id"]: n for n in artifact["entities"]}
        self.relations = {n["id"]: n for n in artifact["relations"]}
        record_scopes = {s["record_id"]: s["entity_id"] for s in artifact["sources"]}
        self.node_scopes = {
            n["id"]: {record_scopes[r] for r in n.get("record_ids", []) if r in record_scopes}
            for n in artifact["entities"]
        }
        self.facts = artifact["facts"]
        self.fact_scopes = [
            {record_scopes[r] for r in f.get("record_ids", []) if r in record_scopes}
            for f in self.facts
        ]
        documents = [
            name_key(
                " ".join(
                    [
                        self.nodes[f["source"]]["name"],
                        self.relations[f["relation"]]["definition"],
                        self.nodes[f["target"]]["name"],
                    ]
                )
            ).split()
            for f in self.facts
        ]
        self.bm25 = (
            prepare_bm25(
                [{"image_id": str(i), "text": " ".join(d)} for i, d in enumerate(documents)],
                1.2,
                0.75,
            )
            if documents
            else None
        )
        # Only owner relations can propagate evidence; never traverse via shared color nodes.
        self.parents = defaultdict(set)
        for f in self.facts:
            relation = self.relations[f["relation"]]["name"]
            if relation in {"LOCATED_IN", "PART_OF"}:
                self.parents[f["source"]].add(f["target"])

    def rank(self, text, dense_nodes=(), limit=5, evidence_limit=30):
        scores, evidence = defaultdict(float), defaultdict(list)
        lexical = keyword_search(text, self.bm25, evidence_limit) if self.bm25 else []
        lexical_places, dense_places = [], []
        for hit in lexical:
            i = int(hit["image_id"])
            fact = self.facts[i]
            for scope in sorted(self.fact_scopes[i]):
                if scope not in lexical_places:
                    lexical_places.append(scope)
                evidence[scope].append(
                    {
                        "kind": "fact",
                        "fact_id": fact["id"],
                        "score": hit["score"],
                        "triple": [
                            self.nodes[fact["source"]]["name"],
                            self.relations[fact["relation"]]["name"],
                            self.nodes[fact["target"]]["name"],
                        ],
                    }
                )
        for node_id, similarity in dense_nodes:
            if node_id not in self.nodes:
                continue
            reached, frontier = {node_id}, {node_id}
            for _ in range(2):
                frontier = {p for i in frontier for p in self.parents[i]} - reached
                reached.update(frontier)
            scopes = set().union(*(self.node_scopes.get(i, set()) for i in reached))
            for scope in sorted(scopes):
                if scope not in dense_places:
                    dense_places.append(scope)
                evidence[scope].append(
                    {
                        "kind": "node",
                        "node_id": node_id,
                        "name": self.nodes[node_id]["name"],
                        "score": float(similarity),
                    }
                )
        for branch in (lexical_places, dense_places):
            for rank, scope in enumerate(branch, 1):
                scores[scope] += 1 / (60 + rank)
        return [
            {
                "entity_id": scope,
                "score": scores[scope],
                "verified": False,
                "mode": "unverified",
                "evidence": evidence[scope][:10],
            }
            for scope in sorted(scores, key=lambda s: (-scores[s], s))[:limit]
        ]
