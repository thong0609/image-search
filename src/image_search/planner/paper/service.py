"""Paper planner as a structured fallback: re-ranks whole-query results, never filters.

Used only when the heuristic planner produces no plan. Graph patterns and place names
give scope tiers (graph ∩ place first, then place, else graph); retrieved images inside
a tier move to the front, order otherwise kept. Nothing is injected or removed, so a
wrong scope can only reorder. Snapshot, gazetteer and parser are loaded once.
"""

import logging
import time
from collections import defaultdict
from threading import Lock

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from image_search.planner.paper.annotations import LITERALS
from image_search.planner.paper.dependency import MemoryDependencyGraph
from image_search.planner.paper.places import Gazetteer
from image_search.planner.paper.planner import PaperPlanner
from image_search.planner.paper.query import NameIndex
from image_search.planner.paper.resources import Resources

FAILED = {"unresolved", "empty", "error"}


class PaperSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="IMAGE_SEARCH_PAPER_", env_file=".env", extra="ignore"
    )

    fallback: bool = False
    stanza_dir: str = "var/models/stanza"
    stanza_package: str = "default_fast"
    timeout: float = Field(default=2.0, gt=0)


def scopes_of(records):
    return {s for r in records if r.get("answer0") for s in r["answer0"]}


def combine(graph_scopes, locations):
    """Scope tiers from graph and place evidence (same policy as the evaluation)."""
    found = [set(x["scopes"]) for x in locations if x["scopes"]]
    located = set.intersection(*found) if found else set()
    if found and not located:
        # Different places usually belong to different targets: keep each of them.
        located = set.union(*found)
    if graph_scopes and located:
        return [graph_scopes & located, located], located
    return [located or graph_scopes], located


def scope_images(graph, scope_ids):
    return graph.images_for(graph.source_ids(graph.canonical_ids(scope_ids)))


class ScopeIndex:
    """scope_images() for one graph snapshot, computed in memory instead of three queries."""

    def __init__(self, graph):
        self.key = (graph.dataset, graph.snapshot)
        self.sources, self.by_source, self.images = {}, defaultdict(set), defaultdict(set)
        for row in graph.read(
            "MATCH (e:Entity {dataset_id:$dataset,metadata_sha256:$snapshot}) "
            "RETURN e.entity_id AS entity_id, e.source_ids AS source_ids"
        ):
            self.sources[row["entity_id"]] = set(row["source_ids"] or [])
            for source in row["source_ids"] or []:
                self.by_source[source].add(row["entity_id"])
        for row in graph.read(
            "MATCH (i:Image {dataset_id:$dataset,metadata_sha256:$snapshot})"
            "-[:DEPICTS]->(e:Entity {dataset_id:$dataset,metadata_sha256:$snapshot}) "
            "RETURN i.image_id AS image_id, e.entity_id AS entity_id"
        ):
            self.images[row["entity_id"]].add(row["image_id"])

    def entities_of(self, sources):
        return {e for s in sources for e in self.by_source.get(s, ())}

    def __call__(self, scope_ids):
        canonical = self.entities_of(scope_ids)
        sources = {x for e in canonical for x in self.sources.get(e, ())}
        return {i for e in self.entities_of(sources) for i in self.images.get(e, ())}


def boost(graph, ranked, tiers, allowed_for=None):
    """Promote retrieved images inside each tier, first tier first."""
    allowed_for = allowed_for or (lambda scope: scope_images(graph, scope))
    for scope_ids in reversed([t for t in tiers if t]):
        allowed = allowed_for(scope_ids)
        inside = [r for r in ranked if r["image_id"] in allowed]
        ranked = inside + [r for r in ranked if r["image_id"] not in allowed]
    return ranked


class PaperFallback:
    def __init__(self, graph, qdrant, catalog, settings=None, nlp=None, annotations=None):
        self.settings = settings or PaperSettings()
        self.graph = graph
        self.generation = graph.settings.open_generation
        self.lock = Lock()  # Stanza pipelines are not thread-safe
        self.resources = Resources(graph.driver, graph.settings.database, self.generation, qdrant)
        self.schema = self.resources.load_or_initialize(annotations or LITERALS)
        self.resources.name_index = NameIndex(
            self.resources.query(
                "MATCH (n:OfflineEntity {generation:$g}) "
                "RETURN n.id AS id, n.name_keys AS name_keys",
                g=self.generation,
            )
        )
        self.places = Gazetteer(self.scope_texts(catalog))
        self.nlp = nlp or self.load_parser()
        self.planner = PaperPlanner(
            self.resources,
            self.schema,
            self.nlp,
            dependency=MemoryDependencyGraph,
            image_search=True,
            places=self.places,
        )
        self.nlp("Tìm ảnh cổng trắng.")  # warm-up

    def load_parser(self):
        import stanza

        return stanza.Pipeline(
            "vi",
            dir=self.settings.stanza_dir,
            package=self.settings.stanza_package,
            processors="tokenize,pos,lemma,depparse",
            lemma_use_identity=True,
            use_gpu=False,
            download_method=None,
            verbose=False,
        )

    def scope_texts(self, catalog):
        """Trusted names/titles per scope, plus GeographicArea/Address node names."""
        texts = defaultdict(list)
        for records in catalog.records.values():
            for record in records:
                texts[record["entity_id"]] += [record["entity_name"], record.get("page_title")]
        moved = {c["id"]: c["new"] for c in self.schema["type_corrections"]}
        for node in self.resources.query(
            "MATCH (n:OfflineEntity {generation:$g}) RETURN n.id AS id, n.name AS name,"
            "labels(n) AS labels, n.source_scopes AS scopes",
            g=self.generation,
        ):
            label = moved.get(node["id"]) or next(
                (x for x in node["labels"] if x != "OfflineEntity"), "Unknown"
            )
            if label in {"GeographicArea", "Address"}:
                for scope in node["scopes"] or []:
                    texts[scope].append(node["name"])
        return texts

    def scopes(self, text):
        """(tiers, details). Graph patterns need a relation or a record-level match."""
        started = time.perf_counter()
        with self.lock:
            compiled, trace = self.planner.plan(text)
        parsed = time.perf_counter()
        graph_scopes = set()
        if compiled:
            cypher, params = compiled
            graph_scopes = scopes_of(self.resources.query(cypher, **params))
            relaxed = trace["stages"]["relaxed"]
            if not graph_scopes and len(relaxed) >= 2:
                # Instances are per record: all constrained nodes must share one record.
                per_node = [scopes_of(self.resources.query(c, **p)) for c, p in relaxed]
                graph_scopes = set.intersection(*per_node)
                trace["mode"] = "relaxed" if graph_scopes else trace["mode"]
            if not graph_scopes:
                trace["mode"] = "empty"
            elif not trace["stages"]["triples"]["edges"] and trace["mode"] != "relaxed":
                # A single named node adds nothing that text retrieval lacks.
                trace["mode"], graph_scopes = "no_relation", set()
        tiers, located = combine(graph_scopes, trace["stages"].get("locations", []))
        details = dict(
            mode=trace["mode"],
            graph_scopes=len(graph_scopes),
            place_scopes=len(located),
            locations=[x["key"] for x in trace["stages"].get("locations", [])],
            spelling=trace["stages"].get("spelling", []),
            timing_ms={
                "parse": (parsed - started) * 1000,
                "query": (time.perf_counter() - parsed) * 1000,
            },
        )
        return tiers, details, trace, graph_scopes, located

    def allowed(self, scope_ids):
        index = getattr(self, "_scope_index", None)
        if index is None or index.key != (self.graph.dataset, self.graph.snapshot):
            index = self._scope_index = ScopeIndex(self.graph)
        return index(scope_ids)

    def warm(self):
        self.allowed(set())

    def mark_strong(self, result, scope_ids):
        """Ảnh thuộc nơi graph tìm được là ảnh khớp; nơi chỉ từ địa danh thì không."""
        allowed_for = getattr(self, "allowed", None) or (
            lambda scope: scope_images(self.graph, scope)
        )
        allowed = allowed_for(scope_ids)
        for group in result["groups"]:
            group["results"] = [
                {**r, "match": "strong"} if r["image_id"] in allowed else r
                for r in group["results"]
            ]
        return result

    def rerank(self, result, tiers):
        for group in result["groups"]:
            group["results"] = boost(self.graph, group["results"], tiers, self.allowed)
            if group.get("candidates"):
                group["candidates"] = boost(self.graph, group["candidates"], tiers, self.allowed)
        return result


def safe_scopes(fallback, text):
    try:
        return fallback.scopes(text)
    except Exception as error:  # noqa: BLE001 - fallback must never break search
        logging.getLogger(__name__).warning("Paper fallback failed: %s", type(error).__name__)
        return [], {"mode": "error", "error_type": type(error).__name__}, None, set(), set()
