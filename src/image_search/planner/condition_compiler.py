"""Compile a small, fully consumed scope grammar using published graph facts.

No fuzzy matching, graph writes, or extra model requests. Unsupported words and different
containment layouts remain unresolved rather than selecting an arbitrary place.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

from image_search.adapters.qdrant.metadata import name_key
from image_search.graph.pattern import GraphPattern

# These are query grammar/edge semantics, not a whitelist for graph extraction.
PLACES = (
    "công viên",
    "sở thú",
    "nhà ga",
    "bến xe",
    "cửa hàng",
    "nhà thờ",
    "khu chợ",
    "chợ",
    "chùa",
    "cửa khẩu",
)
PARTS = (
    "biển hiệu",
    "mặt tiền",
    "cổng",
    "mái",
    "cửa",
    "đường hầm",
    "đường ray",
    "mặt hồ",
    "hồ",
    "băng rôn",
)
PROPERTY_RELATIONS = {
    "HAS_COLOR",
    "MADE_OF",
    "HAS_SHAPE",
    "HAS_SIZE",
    "HAS_CONSTRUCTION_STATUS",
    "HAS_ROOF_TYPE",
    "HAS_ROOF_STYLE",
}
# Traversal is child -> owner; keep the actual edge direction in the resulting pattern.
CHILD_TO_OWNER = {"LOCATED_IN", "PART_OF"}
OWNER_TO_CHILD = {
    "HAS_FEATURE",
    "HAS_ARCHITECTURAL_FEATURE",
    "HAS_FACADE",
    "HAS_SIGNAGE",
    "HAS_BANNERS",
}
MAX_STATES = 256


@dataclass(frozen=True)
class Requirement:
    subject: str
    relation: str
    value: str


@dataclass
class Compilation:
    pattern: GraphPattern | None
    reason: str
    requirements: list[Requirement]
    unresolved: list[str]

    def metadata(self):
        return {
            "status": "compiled" if self.pattern else "unresolved",
            "reason": self.reason,
            "requirements": [vars(r) for r in self.requirements],
            "unresolved_conditions": self.unresolved,
        }


def prefix(name, term):
    return name == term or name.startswith(term + " ")


class ScopeCompiler:
    def __init__(self, artifact):
        self.nodes = {r["id"]: r for r in artifact["entities"]}
        relations = {r["id"]: r["name"] for r in artifact["relations"]}
        self.names = {
            i: {name_key(n) for n in [r["name"], *r.get("aliases", [])]}
            for i, r in self.nodes.items()
        }
        self.facts = [
            (f["source"], relations[f["relation"]], f["target"]) for f in artifact["facts"]
        ]
        record_scopes = {r["record_id"]: r["entity_id"] for r in artifact.get("sources", [])}
        self.fact_scopes = defaultdict(set)
        for fact in artifact["facts"]:
            key = (fact["source"], relations[fact["relation"]], fact["target"])
            self.fact_scopes[key].update(
                record_scopes[rid] for rid in fact.get("record_ids", []) if rid in record_scopes
            )
        self.properties = defaultdict(list)
        self.parents = defaultdict(list)
        self.values = defaultdict(set)
        for a, rel, b in self.facts:
            if rel in PROPERTY_RELATIONS:
                self.properties[a].append((a, rel, b))
                for value in self.names[b]:
                    self.values[value].add(rel)
            if rel in CHILD_TO_OWNER:
                self.parents[a].append((b, (a, rel, b)))
            elif rel in OWNER_TO_CHILD:
                self.parents[b].append((a, (a, rel, b)))
        self.roles = sorted({name_key(p) for p in PARTS}, key=len, reverse=True)
        self.places = {name_key(p) for p in PLACES}

    def matches(self, node, term):
        return any(prefix(n, term) for n in self.names[node])

    def descriptor(self, text):
        """Consume every word of a part description; infer property from actual registry."""
        if re.search(r"\b(không|chưa|vắng|trừ|hoặc)\b", unicodedata.normalize("NFC", text).lower()):
            return None
        key = name_key(text)
        role = next((p for p in self.roles if prefix(key, p)), None)
        if role is None:
            return None
        remaining = key[len(role) :].strip()
        requirements = []
        while remaining:
            explicit = None
            for marker, relation in (
                ("lam bang ", "MADE_OF"),
                ("bang ", "MADE_OF"),
                ("mau ", "HAS_COLOR"),
            ):
                if remaining.startswith(marker):
                    explicit = relation
                    remaining = remaining[len(marker) :]
                    break
            choices = [v for v in self.values if prefix(remaining, v)]
            if not choices:
                return None
            value = max(choices, key=len)
            relations = self.values[value] & ({explicit} if explicit else PROPERTY_RELATIONS)
            if len(relations) != 1:
                return None
            requirements.append(Requirement(role, next(iter(relations)), value))
            remaining = remaining[len(value) :].strip()
        return role, requirements

    def parse(self, description, extras):
        # OR, negation, punctuation clauses and unknown modifiers are deliberately unsupported.
        if re.search(r"\b(hoac|khong|chua|tru|hay)\b|[;:]", name_key(description)):
            return None
        if re.search(r"\bvắng\b", unicodedata.normalize("NFC", description).lower()):
            return None
        if re.search(r"[;:]", description):
            return None
        match = re.fullmatch(r"(.+?) co (.+)", name_key(description))
        if not match or match[1] not in self.places:
            return None
        root, body = match.groups()
        descriptors = [self.descriptor(part) for part in re.split(r"\s+va\s+", body)]
        if not descriptors or any(d is None for d in descriptors):
            return None
        roles = [d[0] for d in descriptors]
        # Repeated roles could refer to distinct objects; don't collapse them by name.
        if len(roles) != len(set(roles)):
            return None
        requirements = [r for _, rs in descriptors for r in rs]
        for extra in extras:
            key = name_key(extra)
            if key == name_key(description):
                continue
            # The compiler must also cover every condition separately reported by the model.
            parsed = self.descriptor(extra)
            if parsed is None or parsed[0] not in roles or not set(parsed[1]) <= set(requirements):
                return None
        return root, roles, requirements

    def paths(self, node, root):
        found, queue = [], [(node, (), {node})]
        visited = 0
        while queue:
            current, edges, seen = queue.pop()
            visited += 1
            if visited > MAX_STATES:
                return None
            if current != node and self.matches(current, root):
                found.append((current, edges))
                continue
            if len(edges) >= 3:
                continue
            for parent, edge in self.parents.get(current, ()):
                if parent not in seen:
                    queue.append((parent, (*edges, edge), seen | {parent}))
        return found

    def compile(self, description, extras=()):
        unresolved = list(dict.fromkeys([description, *extras]))
        parsed = self.parse(description, extras)
        if parsed is None:
            return Compilation(None, "unsupported_or_ambiguous_condition", [], unresolved)
        root, roles, requirements = parsed
        options = {}
        for role in roles:
            needed = [r for r in requirements if r.subject == role]
            choices = []
            for node in sorted(self.nodes):
                if not self.matches(node, role):
                    continue
                evidence = []
                for r in needed:
                    matching = [
                        f
                        for f in self.properties.get(node, ())
                        if f[1] == r.relation and r.value in self.names[f[2]]
                    ]
                    if len(matching) != 1:
                        break
                    evidence.extend(matching)
                else:
                    paths = self.paths(node, root)
                    if paths is None:
                        return Compilation(None, "candidate_limit", requirements, unresolved)
                    choices.extend((owner, node, (*edges, *evidence)) for owner, edges in paths)
            if not choices:
                return Compilation(
                    None, "missing_property_or_containment", requirements, unresolved
                )
            if len(choices) > MAX_STATES:
                return Compilation(None, "candidate_limit", requirements, unresolved)
            options[role] = choices
        # All clauses must refer to the same root, not merely share color/material nodes.
        states = [(None, {}, ())]
        for role in roles:
            states = [
                (owner, {**bindings, role: node}, tuple(dict.fromkeys((*edges, *facts))))
                for current, bindings, edges in states
                for owner, node, facts in options[role]
                if (current is None or current == owner) and node not in bindings.values()
            ]
            if len(states) > MAX_STATES:
                return Compilation(None, "candidate_limit", requirements, unresolved)
        if not states:
            return Compilation(None, "no_common_place", requirements, unresolved)
        patterns = {}
        for owner, bindings, facts in states:
            scopes = [self.fact_scopes[f] for f in facts]
            if not scopes or not set.intersection(*scopes):
                continue
            pattern = self.make_pattern(root, owner, bindings, facts, requirements)
            if pattern is None:
                return Compilation(
                    None, "pattern_limit_or_alias_collision", requirements, unresolved
                )
            patterns[pattern.model_dump_json()] = pattern
        if not patterns:
            return Compilation(None, "no_shared_source_scope", requirements, unresolved)
        if len(patterns) != 1:
            return Compilation(None, "ambiguous_containment", requirements, unresolved)
        return Compilation(next(iter(patterns.values())), "graph_evidence", requirements, [])

    def make_pattern(self, root, owner, bindings, facts, requirements):
        node_ids = {i for a, _, b in facts for i in (a, b)}
        if len(node_ids) > 8 or len(facts) > 8:
            return None
        labels = {owner: (root, "prefix")}
        labels.update({i: (role, "prefix") for role, i in bindings.items()})
        for r in requirements:
            source = bindings[r.subject]
            target = next(
                b
                for a, rel, b in facts
                if a == source and rel == r.relation and r.value in self.names[b]
            )
            if target in labels and labels[target] != (r.value, "exact"):
                return None
            labels[target] = (r.value, "exact")
        # Do not anchor to a found place name; equivalent places remain eligible.
        ordered = [owner, *[bindings[r] for r in sorted(bindings)]]
        ordered.extend(sorted(node_ids - set(ordered), key=lambda i: (labels.get(i, ("", "")), i)))
        ids = {node: f"n{i}" for i, node in enumerate(ordered)}
        return GraphPattern.model_validate(
            {
                "nodes": [
                    {
                        "id": ids[i],
                        "name": labels.get(i, (None, "exact"))[0],
                        "match": labels.get(i, (None, "exact"))[1],
                    }
                    for i in ordered
                ],
                "edges": sorted(
                    [{"source": ids[a], "relation": rel, "target": ids[b]} for a, rel, b in facts],
                    key=lambda e: (e["source"], e["relation"], e["target"]),
                ),
                "result_node": ids[owner],
            }
        )
