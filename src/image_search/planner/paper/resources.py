"""Algorithm 1: Neo4j schema/property extraction and relational dictionary."""

import inspect
import json
import re
import sys
import unicodedata
from collections import defaultdict
from hashlib import sha256

from image_search.adapters.qdrant.metadata import name_key
from image_search.adapters.qdrant.vectors import read_metadata, save_metadata
from image_search.planner.paper import annotations as annotation_module
from image_search.planner.paper import places as places_module
from image_search.planner.paper import relations as relations_module
from image_search.planner.paper import types as types_module
from image_search.planner.paper.annotations import PRONOUNS, TECHNICAL_PROPERTIES
from image_search.planner.paper.relations import group, relation_literals
from image_search.planner.paper.types import type_overlay

TONES = "\u0300\u0301\u0303\u0309\u0323"


def unify_tone(syllable):
    """Old/new tone placement are the same word: hoà → hòa, thuý → thúy (not quý)."""
    decomposed = unicodedata.normalize("NFD", syllable)
    tone = [c for c in decomposed if c in TONES]
    base = "".join(c for c in decomposed if c not in TONES)
    if len(tone) == 1 and re.search(r"(?<!q)(oa|oe|uy)$", base):
        decomposed = base[:-1] + tone[0] + base[-1]
    return unicodedata.normalize("NFC", decomposed)


def normalize(value):
    """Paper §5.2.1: lowercase and unify diacritics; punctuation is not part of a literal."""
    words = re.findall(r"\w+", unicodedata.normalize("NFC", value).casefold())
    return " ".join(map(unify_tone, words))


CLASS_STOPWORDS = {
    "của",
    "và",
    "ở",
    "tại",
    "trong",
    "với",
    "có",
    "các",
    "những",
    "cho",
    "từ",
    "trên",
    "dưới",
    "bên",
    "phía",
    "một",
    "hai",
    "ba",
}


RESOURCE_MODULES = [
    annotation_module,
    relations_module,
    types_module,
    places_module,
    sys.modules[__name__],
]


def class_literals(entries, min_names=3, max_syllables=3):
    """Alg.1 step 5 lexical variations for Vietnamese: a shared leading noun phrase.

    Names are specific instances ("Cổng chính Bến xe Mỹ Đình"), users type the class
    ("cổng"). A prefix shared by at least `min_names` distinct names becomes a literal
    matching every name that starts with it; it keeps only its majority type.
    An exact-name entry with the same literal and type is subsumed by the prefix entry.
    """
    counts = defaultdict(lambda: defaultdict(set))
    for e in entries:
        if e["kind"] != "value":
            continue
        words = e["literal"].split()
        for k in range(1, min(max_syllables, len(words) - 1) + 1):
            prefix = words[:k]
            if prefix[0] in CLASS_STOPWORDS or prefix[-1] in CLASS_STOPWORDS:
                continue
            if any(w.isdigit() for w in prefix):
                continue
            counts[" ".join(prefix)][e["owner"]].add(e["literal"])
    added = {}
    for prefix, owners in counts.items():
        owner, names = max(owners.items(), key=lambda item: (len(item[1]), item[0]))
        if len(names) >= min_names:
            added[prefix, owner] = dict(
                literal=prefix,
                kind="value",
                owner=owner,
                property="name_keys",
                value=name_key(prefix),
                match="prefix",
            )
    kept = [
        e for e in entries if not (e["kind"] == "value" and (e["literal"], e["owner"]) in added)
    ]
    return kept + list(added.values())


class Resources:
    """Alg.1 Schema Graph and Dictionary for one published generation.

    The snapshot is derived from the graph, stored in Qdrant next to the graph registry
    (project rule: index metadata lives in Qdrant), and held in RAM for planning.
    Schema paths are computed in memory; nothing is written to Neo4j.
    """

    def __init__(self, driver, database, generation, qdrant=None):
        self.driver, self.database, self.generation, self.qdrant = (
            driver,
            database,
            generation,
            qdrant,
        )
        self.snapshot = None
        self._adjacency = None

    @property
    def collection(self):
        return "paper_planner_" + sha256(self.generation.encode()).hexdigest()[:16]

    def query(self, query, **params):
        return [
            dict(r)
            for r in self.driver.execute_query(
                query, parameters_=params, database_=self.database
            ).records
        ]

    def initialize(self, annotations=None):
        annotations = annotations or {}
        # APOC discovers the storage schema when installed; instances come from the generation.
        try:
            apoc = self.query(
                "CALL apoc.meta.graph() YIELD nodes,relationships "
                "RETURN [n IN nodes | n.name] AS labels, "
                "[r IN relationships | type(r)] AS relationships"
            )
        except Exception:  # noqa: BLE001 - optional plugin, schema comes from instances
            apoc = None
        nodes = self.query(
            "MATCH (n:OfflineEntity {generation:$g}) "
            "RETURN n.id AS id,labels(n) AS labels,properties(n) AS properties",
            g=self.generation,
        )
        edges = self.query(
            "MATCH (a:OfflineEntity {generation:$g})-[r]->"
            "(b:OfflineEntity {generation:$g}) WHERE r.predicate_id IS NOT NULL "
            "RETURN a.id AS source,b.id AS target,type(r) AS relation,"
            "keys(r) AS properties",
            g=self.generation,
        )
        # Reviewed type overlay (types.py): stored labels stay, the schema uses corrections.
        stored = {
            n["id"]: next((x for x in n["labels"] if x != "OfflineEntity"), "Unknown")
            for n in nodes
        }
        names = {n["id"]: n["properties"].get("name") for n in nodes}
        changes = type_overlay([dict(id=i, name=names[i], type=t) for i, t in stored.items()])
        label_of = {i: changes[i][1] if i in changes else t for i, t in stored.items()}
        overlay = defaultdict(lambda: {"in": [], "out": []})
        for i, (old, new, _rule) in sorted(changes.items()):
            overlay[new]["in"].append(i)
            overlay[old]["out"].append(i)
        types, signatures, relation_properties = defaultdict(set), set(), defaultdict(set)
        entries = []
        for node in nodes:
            for label in [label_of[node["id"]]]:
                if label == "Unknown":
                    continue
                props = node["properties"]
                types[label].update(props)
                for literal in [label, *annotations.get(label, [])]:
                    entries.append(
                        dict(
                            literal=normalize(literal),
                            kind="type",
                            owner=label,
                            property=None,
                            value=None,
                        )
                    )
                for prop, value in props.items():
                    if prop not in TECHNICAL_PROPERTIES:
                        entries.append(
                            dict(
                                literal=normalize(prop),
                                kind="property",
                                owner=label,
                                property=prop,
                                value=None,
                            )
                        )
                    if prop in {"name", "aliases"}:
                        for name in value if isinstance(value, list) else [value]:
                            if isinstance(name, str):
                                entries.append(
                                    dict(
                                        literal=normalize(name),
                                        kind="value",
                                        owner=label,
                                        property="name_keys",
                                        value=name_key(name),
                                    )
                                )
        for edge in edges:
            relation_properties[edge["relation"]].update(edge["properties"])
            a, b = label_of[edge["source"]], label_of[edge["target"]]
            if "Unknown" not in (a, b):
                signatures.add((a, edge["relation"], b))
            # English predicate names are not Vietnamese vocabulary; literals come from the
            # reviewed relation groups (Alg.1 step 4, user annotations).
            for literal in [
                *relation_literals(edge["relation"]),
                *annotations.get(edge["relation"], []),
                *annotations.get(group(edge["relation"]) or "", []),
            ]:
                entries.append(
                    dict(
                        literal=normalize(literal),
                        kind="relation",
                        owner=edge["relation"],
                        property=None,
                        value=None,
                        group=group(edge["relation"]),
                    )
                )
        entries = class_literals(entries)
        # Alg.1: interrogative pronouns per schema node ("ai" → Person).
        pronouns = {label: PRONOUNS.get(label, []) for label in types}
        for label, values in pronouns.items():
            entries.extend(
                dict(literal=normalize(v), kind="pronoun", owner=label, property=None, value=None)
                for v in values
            )
        for entry in list(entries):
            if entry["kind"] == "property":
                entries.extend(
                    {**entry, "literal": normalize(alias)}
                    for alias in annotations.get(entry["property"], [])
                )
        entries = list({json.dumps(e, sort_keys=True): e for e in entries}.values())
        snapshot = {
            "types": {k: sorted(v) for k, v in types.items()},
            "signatures": sorted(signatures),
            "relation_properties": {k: sorted(v) for k, v in relation_properties.items()},
            "dictionary": entries,
            "pronouns": pronouns,
            "apoc": apoc,
            "overlay": {k: v for k, v in overlay.items() if k != "Unknown"},
            "type_corrections": [
                dict(id=i, name=names[i], old=old, new=new, rule=rule)
                for i, (old, new, rule) in sorted(changes.items())
            ],
        }
        version = sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
        return snapshot | {"version": version}

    def fingerprint(self, annotations=None):
        """Changes when graph content or a reviewed resource changes (Alg.1 update rule)."""
        nodes = self.query(
            "MATCH (n:OfflineEntity {generation:$g}) RETURN n.id AS id, labels(n) AS labels,"
            "n.name AS name, n.aliases AS aliases, keys(n) AS keys ORDER BY id",
            g=self.generation,
        )
        edges = self.query(
            "MATCH (a:OfflineEntity {generation:$g})-[r]->(b:OfflineEntity {generation:$g}) "
            "WHERE r.predicate_id IS NOT NULL RETURN a.id AS a, type(r) AS t, b.id AS b, "
            "keys(r) AS keys ORDER BY a, t, b",
            g=self.generation,
        )
        sources = [inspect.getsource(m) for m in RESOURCE_MODULES]
        payload = [self.generation, nodes, edges, annotations or {}, sources]
        return sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()

    def load_or_initialize(self, annotations=None):
        """Reuse the stored snapshot unless the graph or a reviewed resource changed."""
        current = self.fingerprint(annotations)
        stored = None
        if self.qdrant is not None:
            try:
                stored = read_metadata(self.qdrant, self.collection)
            except ValueError:
                stored = None
        if stored and stored.get("generation") == self.generation:
            if stored.get("fingerprint") == current:
                return self.use(stored["snapshot"] | {"reused": True})
        snapshot = self.initialize(annotations)
        if self.qdrant is not None:
            save_metadata(
                self.qdrant,
                self.collection,
                {"generation": self.generation, "fingerprint": current, "snapshot": snapshot},
            )
        return self.use(snapshot | {"reused": False})

    def use(self, snapshot):
        self.snapshot, self._adjacency = snapshot, None
        return snapshot

    def load_dictionary(self):
        return self.snapshot["dictionary"]

    def paths(self, source, target, max_paths=2000):
        """All shortest schema paths, either direction, edges kept in stored direction."""
        if self._adjacency is None:
            self._adjacency = defaultdict(list)
            for a, r, b in self.snapshot["signatures"]:
                self._adjacency[a].append((b, [a, r, b, False]))
                if a != b:
                    self._adjacency[b].append((a, [a, r, b, True]))
        if source == target:
            loops = [e for other, e in self._adjacency[source] if other == source]
            return [[], *[[e] for e in loops]]
        distance, frontier = {source: 0}, [source]
        while frontier and target not in distance:
            following = []
            for node in frontier:
                for other, _ in self._adjacency[node]:
                    if other not in distance:
                        distance[other] = distance[node] + 1
                        following.append(other)
            frontier = following
        if target not in distance:
            return []
        result = []

        def walk(node, path):
            if len(result) >= max_paths:
                return
            if node == target:
                result.append(path)
                return
            for other, edge in self._adjacency[node]:
                if distance.get(other) == distance[node] + 1 and (
                    other == target or distance[other] < distance[target]
                ):
                    walk(other, [*path, edge])

        walk(source, [])
        return result
