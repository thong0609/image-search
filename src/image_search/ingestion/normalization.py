"""A central registry writer for each import, shared by all incoming batches."""

from contextlib import ExitStack

import sqlalchemy as sa

from image_search.adapters.postgres.schema import search_configs
from image_search.adapters.qdrant.client import create_qdrant_client
from image_search.adapters.qdrant.vectors import read_metadata
from image_search.files import read_json
from image_search.graph.activation import combine
from image_search.graph.offline.catalog import CanonicalCatalog
from image_search.graph.offline.extract import Settings, atomic_json
from image_search.graph.offline.models import digest
from image_search.graph.offline.modes import graph_mode
from image_search.graph.offline.normalize import IncrementalNormalizer
from image_search.graph.offline.registry import build


class LazyEncoder:
    def __init__(self, settings, collection, client):
        self.settings, self.collection = settings, collection
        self.index = read_metadata(client, collection)
        self.dimensions = self.index["shape"][1]
        self.vector_store = type("VectorStore", (), {"client": client})()
        self.loaded = None

    def encode_texts(self, texts):
        if self.loaded is None:
            from image_search.embedding.settings import EmbeddingSettings
            from image_search.embedding.siglip2 import Siglip2Embedding

            self.loaded = Siglip2Embedding(
                EmbeddingSettings(),
                collection=self.collection,
                qdrant_timeout=self.settings.qdrant_write_timeout,
            )
        return self.loaded.encode_texts(texts)

    def close(self):
        if self.loaded:
            self.loaded.vector_store.client.close()


class NormalizationSession:
    def __init__(self, offline):
        self.resources = ExitStack()
        try:
            self.initialize(offline)
        except BaseException:
            self.resources.close()
            raise

    def initialize(self, offline):
        self.offline = offline
        self.client = create_qdrant_client(
            offline.settings, timeout=offline.settings.qdrant_write_timeout
        )
        self.resources.callback(self.client.close)
        with offline.engine.connect() as conn:
            active = (
                conn.execute(sa.select(search_configs).where(search_configs.c.status == "active"))
                .mappings()
                .one()
            )
        from image_search.retrieval.settings import RetrievalSettings

        collection = active["vector_index"].get("collection", RetrievalSettings().qdrant_collection)
        self.encoder = LazyEncoder(offline.settings, collection, self.client)
        self.resources.callback(self.encoder.close)
        from image_search.adapters.neo4j.client import create_graph_driver
        from image_search.adapters.neo4j.store import GraphStore
        from image_search.graph.settings import GraphSettings

        self.graph_settings = GraphSettings()
        self.driver = create_graph_driver(self.graph_settings)
        self.resources.callback(self.driver.close)
        self.base_version = digest(
            [active["vector_index"], active["graph_config"], active["graph_revision"]]
        )
        published = active["graph_config"].get("registry_collection")
        # Legacy graph entities are also catalog entries, even before their first open-graph import.
        seed = {"entities": [], "relations": []}
        published_sources = set()
        if published:
            published_artifact = read_metadata(self.client, published)["artifact"]
            published_sources = {
                r["source_entity_id"]
                for r in published_artifact["entities"]
                if r.get("source_entity_id")
            }
        graph = GraphStore(
            self.driver,
            self.graph_settings.model_copy(
                update={
                    "dataset_id": active["graph_config"].get(
                        "dataset_id", self.graph_settings.dataset_id
                    )
                }
            ),
            self.encoder.index["search_metadata_sha256"],
        ).export()
        for row in graph["entities"]:
            if set(row["source_ids"]) & published_sources:
                continue
            seed["entities"].append(
                {
                    "id": row["entity_id"],
                    "name": row["name"],
                    "aliases": row["aliases"],
                    "scope": row["source_ids"][0] if row["source_ids"] else "",
                    "source_scopes": row["source_ids"],
                    "source_ids": row["source_ids"],
                    "source_entity_id": None,
                    "kind": row["kind"],
                    "record_ids": [],
                }
            )
        for predicate in sorted({r[1] for r in graph["relations"]}):
            seed["relations"].append(
                {
                    "id": digest(("relationship", predicate)),
                    "name": predicate,
                    "aliases": [],
                    "definition": "",
                    "direction": "source_to_target",
                }
            )
        work = "graph_canonical_work_" + offline.root["id"].hex + "_" + self.base_version[:12]
        self.catalog = CanonicalCatalog(
            self.client, self.encoder, work, [published] if published else [], seed
        )
        self.folder = offline.folder / "canonical" / self.base_version
        self.resolver = IncrementalNormalizer(
            self.catalog,
            Settings(max_tokens=8192),
            self.folder,
            should_stop=offline.control,
            on_progress=self.report,
            workers=offline.root.get("payload", {}).get("graph", {}).get("workers", 16),
            # Rules mode is LLM-free end to end: exact catalog matches only.
            semantic=graph_mode(offline.root) != "rules",
        )
        self.resources.callback(self.resolver.close)

    def report(self, value):
        self.offline.progress(
            "images_graph" if not getattr(self, "finishing", False) else "normalization",
            normalization=value,
            registry_embedding={
                "completed": self.catalog.embedded,
                "total": self.catalog.embedded,
                "state": "completed",
            },
            registry={"registry_collection": self.catalog.collection},
        )

    def process(self, response):
        self.offline.check()
        path = self.folder / "batches" / f"{digest(response['input'])}.json"
        if path.exists():
            normalized = read_json(path)
        else:
            artifact = build([response])
            normalized = self.resolver.process(artifact)
            # Canonical checkpoint survives a later Neo4j failure.
            atomic_json(path, normalized)
        callback = getattr(self, "on_normalized", self.stage)
        callback(normalized)
        self.report(self.resolver.stats)

    def stage(self, normalized):
        """Idempotent graph write, independently retryable from normalization."""
        self.offline.check()
        path = self.folder / "staged" / f"{digest(normalized)}.json"
        if path.exists():
            return
        if normalized["entities"]:
            from image_search.graph.offline.staging import stage_batch

            stage_batch(
                normalized,
                self.driver,
                self.graph_settings.database,
                job_key=self.catalog.collection,
            )
        atomic_json(path, {"generation": normalized["generation"]})

    def finish(self, records):
        self.finishing = True
        valid = {r["record_id"] for r in records}
        artifacts = [read_json(p) for p in sorted((self.folder / "batches").glob("*.json"))]
        # Prefer checkpoints already filtered to the current eligible records over old
        # batches containing rejected images. Never merge the same record twice.
        artifacts.sort(key=lambda a: any(r["record_id"] not in valid for r in a["sources"]))
        combined = None
        accepted = []
        seen = set()
        for artifact in artifacts:
            # A repaired/rejected image can remove a record after a batch was checkpointed.
            # Preserve the checkpoint, but never publish its rejected provenance.
            artifact = combine(
                None,
                artifact,
                [r for r in artifact["sources"] if r["record_id"] in valid - seen],
            )
            seen.update(r["record_id"] for r in artifact["sources"])
            if not artifact["sources"]:
                continue
            accepted.extend(artifact["sources"])
            combined = combine(combined, artifact, accepted)
        if {r["record_id"] for r in accepted} != valid:
            raise ValueError("Thiếu batch canonical; chưa được publish")
        if combined is None:
            combined = build([])
        combined.pop("generation", None)
        combined["registry_sources"] = self.catalog.vector_sources
        combined["generation"] = digest(combined)
        atomic_json(self.offline.folder / "normalized.json", combined)
        self.offline.progress(
            "graph_staged",
            graph_status="staged",
            entities=len(combined["entities"]),
            facts=len(combined["facts"]),
        )
        return combined

    def close(self):
        self.resources.close()


def normalize_active(artifact, output, max_requests=None):
    """CLI entry point using the same active catalog and checkpoint rules as the website."""
    from types import SimpleNamespace
    from uuid import NAMESPACE_URL, uuid5

    from image_search.adapters.postgres.database import create_database_engine
    from image_search.config import get_settings

    settings = get_settings()
    engine = create_database_engine(settings)
    context = SimpleNamespace(
        engine=engine,
        settings=settings,
        root={"id": uuid5(NAMESPACE_URL, str(output.resolve()) + artifact["generation"])},
        folder=output,
        control=lambda: False,
        check=lambda: None,
        progress=lambda stage, **values: atomic_json(
            output / "progress.json", {"stage": stage, **values}
        ),
    )
    try:
        session = NormalizationSession(context)
        try:
            session.resolver.max_requests = max_requests
            normalized = session.resolver.process(artifact)
            atomic_json(output / "normalized.json", normalized)
            return normalized
        finally:
            session.close()
    finally:
        engine.dispose()
