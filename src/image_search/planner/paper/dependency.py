"""Algorithm 2: persist dependency KG, pair nearest entities and group conjunctions."""

from collections import defaultdict, deque
from uuid import uuid4


class DependencyGraph:
    def __init__(self, resources, words, priority):
        self.resources, self.words, self.priority = resources, words, priority
        self.request_id = uuid4().hex

    def __enter__(self):
        self.resources.query(
            "UNWIND $words AS w CREATE (n:PaperToken {request:$request,id:w.id,text:w.text,"
            "pos:w.upos,dependency:w.deprel})",
            words=self.words,
            request=self.request_id,
        )
        self.resources.query(
            "UNWIND $words AS w MATCH (a:PaperToken {request:$request,id:w.head}),"
            "(b:PaperToken {request:$request,id:w.id}) CREATE (a)-[:PAPER_DEPENDENCY "
            "{name:w.deprel}]->(b)",
            words=self.words,
            request=self.request_id,
        )
        return self

    def pairs(self, mentions):
        rows = self.resources.query(
            "UNWIND $mentions AS mention MATCH (n:PaperToken {request:$request,id:mention.head}) "
            "SET n.mentions=coalesce(n.mentions,[])+[mention.id] RETURN count(n) AS n",
            mentions=mentions,
            request=self.request_id,
        )
        if rows[0]["n"] != len(mentions):
            raise ValueError("Mention has no dependency head")
        paths = self.resources.query(
            "MATCH (a:PaperToken {request:$request}),(b:PaperToken {request:$request}) "
            "WHERE a.mentions IS NOT NULL AND b.mentions IS NOT NULL AND a.id<>b.id "
            "MATCH p=shortestPath((a)-[:PAPER_DEPENDENCY*]-(b)) "
            "RETURN a.mentions AS source,b.mentions AS target,"
            "[n IN nodes(p) | n.id] AS path,[r IN relationships(p) | r.name] AS dependencies",
            request=self.request_id,
        )
        return select_pairs(mentions, paths, self.priority)

    def conjunctions(self):
        return self.resources.query(
            "MATCH (a:PaperToken {request:$request})-[r:PAPER_DEPENDENCY]->"
            '(b:PaperToken {request:$request}) WHERE r.name STARTS WITH "conj" '
            "RETURN a.id AS source,b.id AS target",
            request=self.request_id,
        )

    def __exit__(self, *_):
        self.resources.query(
            "MATCH (n:PaperToken {request:$request}) DETACH DELETE n", request=self.request_id
        )


def select_pairs(mentions, paths, priority):
    """Nearest syntactic neighbour per mention; ties broken by dependency priority."""

    def rank(p):
        return (
            len(p["path"]),
            tuple(sorted(priority.get(d.split(":")[0], 999) for d in p["dependencies"])),
        )

    selected = []
    for mention in mentions:
        choices = [p for p in paths if mention["id"] in p["source"]]
        if choices:
            best = min(map(rank, choices))
            # Keep tied alternatives for schema validation, never choose by node ID.
            selected.extend(p for p in choices if rank(p) == best)
    return selected


class MemoryDependencyGraph:
    """Same contract as DependencyGraph, computed in RAM (tests, low-latency runs)."""

    def __init__(self, resources, words, priority):
        self.words, self.priority = words, priority
        self.neighbors = defaultdict(set)
        for w in words:
            if w["head"]:
                self.neighbors[w["id"]].add((w["head"], w["deprel"]))
                self.neighbors[w["head"]].add((w["id"], w["deprel"]))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def path(self, start, end):
        queue, seen = deque([(start, [start], [])]), {start}
        while queue:
            node, nodes, deps = queue.popleft()
            if node == end:
                return nodes, deps
            for other, dep in sorted(self.neighbors[node]):
                if other not in seen:
                    seen.add(other)
                    queue.append((other, [*nodes, other], [*deps, dep]))
        return None

    def pairs(self, mentions):
        heads = defaultdict(list)
        for m in mentions:
            heads[m["head"]].append(m["id"])
        paths = []
        for a in heads:
            for b in heads:
                found = a != b and self.path(a, b)
                if found:
                    paths.append(
                        dict(source=heads[a], target=heads[b], path=found[0], dependencies=found[1])
                    )
        return select_pairs(mentions, paths, self.priority)

    def conjunctions(self):
        return [
            dict(source=w["head"], target=w["id"])
            for w in self.words
            if w["head"] and w["deprel"].startswith("conj")
        ]
