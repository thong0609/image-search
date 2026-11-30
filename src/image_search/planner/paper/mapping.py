"""Schema validation for all five node/property pair categories (paper §5.2.6)."""

import json
from collections import defaultdict, deque


def schema_paths(schema, source, target):
    """Enumerate simple schema paths in either direction, including implicit owners.

    No domain relation whitelist. An edge can be traversed in reverse but is retained
    in its original direction in the query IR. Semantic validation happens separately.
    """
    if source == target:
        yield []
    queue = deque([(source, [], {source})])
    while queue:
        current, path, visited = queue.popleft()
        for a, r, b in schema["signatures"]:
            if current not in {a, b}:
                continue
            nxt = b if current == a else a
            edge = (a, r, b, current == b)
            if nxt == target:
                yield [*path, edge]
            elif nxt not in visited:
                queue.append((nxt, [*path, edge], visited | {nxt}))


def validate_pair(schema, left, right, relation_literals, path_search=None):
    """Type and property candidates are retained until schema/relationship validation."""
    result = []
    for a in left:
        for b in right:
            if a["owner"] not in schema["types"] or b["owner"] not in schema["types"]:
                continue
            if a.get("property") and a["property"] not in schema["types"][a["owner"]]:
                continue
            if b.get("property") and b["property"] not in schema["types"][b["owner"]]:
                continue
            for path in (path_search or (lambda a, b: schema_paths(schema, a, b)))(
                a["owner"], b["owner"]
            ):
                if not path:
                    if a["kind"] == "property" or b["kind"] == "property":
                        result.append((a, b, path))
                elif relation_literals & {edge[1] for edge in path}:
                    result.append((a, b, path))
    return result


UNDIRECTED = "~"


def resolve(options, explicit):
    """Paper §5.2.8: lexical relation evidence resolves ambiguity among validated paths.

    Prefer paths whose relations were named in the query, then shorter paths. Remaining
    paths that visit the same node types differ only by relation or direction: they are
    merged into one alternative per edge (A|B), and an edge seen in both directions
    becomes undirected ("~A|B"): "cổng của chùa" and "chùa có cổng" state one constraint.
    Different type interpretations stay ambiguous.
    """
    if not options:
        return None

    def score(option):
        relations = [edge[1] for edge in option[2]]
        return (-sum(r in explicit for r in relations), len(relations))

    def visited(owner, path):
        labels = [owner]
        for a, _r, b, reverse in path:
            labels.append(a if reverse else b)
        return tuple(labels)

    best = min(map(score, options))
    groups = defaultdict(list)
    for left, right, path in (o for o in options if score(o) == best):
        key = (
            json.dumps(left, sort_keys=True),
            json.dumps(right, sort_keys=True),
            visited(left["owner"], path),
        )
        groups[key].append(path)
    if len(groups) != 1:
        return None
    (left, right, _labels), paths = next(iter(groups.items()))
    merged = []
    for i, (a, _r, b, reverse) in enumerate(paths[0]):
        relations = "|".join(sorted({p[i][1] for p in paths}))
        directions = {(p[i][0], p[i][2], bool(p[i][3])) for p in paths}
        merged.append([a, (UNDIRECTED if len(directions) > 1 else "") + relations, b, reverse])
    return json.loads(left), json.loads(right), merged
