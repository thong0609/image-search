"""Dependency and registry diagnostics; never used by the serving planner."""

import re
import unicodedata
from collections import defaultdict, deque


def dependency_path(words, start, end):
    neighbors = defaultdict(set)
    for word in words:
        if word["head"]:
            neighbors[word["id"]].add(word["head"])
            neighbors[word["head"]].add(word["id"])
    queue = deque([(start, [start])])
    seen = {start}
    while queue:
        node, path = queue.popleft()
        if node == end:
            return path
        for other in sorted(neighbors[node] - seen):
            seen.add(other)
            queue.append((other, [*path, other]))
    return []


def phrase_head(words, phrase):
    """Find a unique contiguous mention; keep syntactic head of compound phrases."""
    wanted = re.findall(r"\w+", unicodedata.normalize("NFC", phrase).casefold())
    units = [
        (w["id"], t)
        for w in words
        for t in re.findall(r"\w+", unicodedata.normalize("NFC", w["text"]).casefold())
    ]
    matches = []
    for start in range(len(units) - len(wanted) + 1):
        if [t for _, t in units[start : start + len(wanted)]] != wanted:
            continue
        ids = {i for i, _ in units[start : start + len(wanted)]}
        roots = [w["id"] for w in words if w["id"] in ids and w["head"] not in ids]
        if len(roots) == 1:
            matches.append(roots[0])
    return matches[0] if len(matches) == 1 else None


def lexical_mentions(words, artifact):
    """Exact alias phrase matching, retain ambiguity and prefer longest spans."""
    lookup = defaultdict(set)
    for node in artifact["entities"]:
        for name in [node["name"], *node.get("aliases", [])]:
            lookup[" ".join(re.findall(r"\w+", unicodedata.normalize("NFC", name).casefold()))].add(
                node["id"]
            )
    hits = []
    for phrase, ids in lookup.items():
        head = phrase_head(words, phrase)
        if head is not None:
            hits.append({"phrase": phrase, "head": head, "candidates": sorted(ids)})
    return sorted(hits, key=lambda h: (-len(h["phrase"].split()), h["phrase"]))


def attach(words, modifier, subjects):
    """First mentioned subject on the modifier's ancestor chain; no gold target input."""
    head = phrase_head(words, modifier)
    by_id = {w["id"]: w for w in words}
    candidates = {phrase_head(words, s): s for s in subjects}
    seen = set()
    while head and head not in seen:
        seen.add(head)
        if head in candidates:
            return candidates[head]
        head = by_id[head]["head"]
    return None


def schema_paths(signatures, source_type, target_type, max_hops=3):
    """All bounded directed schema paths; no arbitrary shortest-path winner.

    Signatures must be curated semantic (source type, predicate, target type) triples,
    not the storage labels OfflineEntity/OFFLINE_FACT. Does not invent reverse edges.
    """
    adjacency = defaultdict(list)
    for source, relation, target in signatures:
        adjacency[source].append((source, relation, target))
    queue = deque([(source_type, [], {source_type})])
    paths = []
    while queue:
        current, edges, seen = queue.popleft()
        if len(edges) >= max_hops:
            continue
        for edge in sorted(set(adjacency[current])):
            if edge[2] == target_type:
                paths.append([*edges, edge])
            elif edge[2] not in seen:
                queue.append((edge[2], [*edges, edge], seen | {edge[2]}))
    return paths
