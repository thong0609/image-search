"""Single-admission local importer; PostgreSQL advisory lock survives no process crash.

Staging artifacts contain source metadata/media only. Vectors persist in Qdrant.
Each item is checkpointed before publication; retries reuse staged vectors.
"""

import hashlib
import io
import json
import logging

import httpx
import sqlalchemy as sa
from PIL import Image, ImageOps
from qdrant_client import models

from image_search.adapters.postgres.schema import jobs, search_configs
from image_search.adapters.qdrant.vectors import point_id
from image_search.baseline.download import fetch_bytes
from image_search.embedding.encoder import load_encoder, normalize, processor_hash
from image_search.embedding.settings import EmbeddingSettings
from image_search.ingestion.downloads import Downloads
from image_search.ingestion.offline import ImageGraphStream, OfflineImport, PipelinePaused
from image_search.ingestion.stages import StageProgress, StageQueue


class ImportWorker:
    def __init__(self, engine, client, settings):
        self.engine, self.client, self.settings = engine, client, settings
        self.model = self.processor = None

    def update(self, uid, **values):
        with self.engine.begin() as conn:
            conn.execute(jobs.update().where(jobs.c.id == uid).values(**values))

    def run_once(self):
        # One writer for a local machine. OS/database connection loss releases the lock.
        with self.engine.connect() as lock:
            if not lock.scalar(sa.text("SELECT pg_try_advisory_lock(1948603)")):
                return False
            try:
                return self.process_next()
            finally:
                lock.execute(sa.text("SELECT pg_advisory_unlock(1948603)"))
                lock.commit()

    def process_next(self):
        from image_search.ingestion.publish import Publisher

        with self.engine.begin() as conn:
            root = (
                conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.type == "csv_import", jobs.c.status.in_(["pending", "running"]))
                    .order_by(jobs.c.created_at)
                    .limit(1)
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            if not root:
                return False
            root = dict(root)
            conn.execute(jobs.update().where(jobs.c.id == root["id"]).values(status="running"))
        offline = OfflineImport(self.engine, self.settings, root)
        graph_enabled = root["payload"].get("graph", {}).get("enabled", False)
        graph_stream = None
        image_queue = None
        downloads = None
        stages = StageProgress(offline)
        publisher = Publisher(self.engine, self.client, self.settings, root)
        try:
            with self.engine.begin() as conn:
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(1948602)"))
                active = (
                    conn.execute(
                        sa.select(search_configs)
                        .where(search_configs.c.status == "active")
                        .with_for_update()
                    )
                    .mappings()
                    .one()
                )
                gate = dict(active["maintenance"])
                if gate.get("writes_blocked") and gate.get("import_id") != str(root["id"]):
                    raise ValueError("Maintenance is owned by another operation")
                conn.execute(
                    search_configs.update()
                    .where(search_configs.c.id == active["id"])
                    .values(
                        maintenance={**gate, "writes_blocked": True, "import_id": str(root["id"])}
                    )
                )
            if root["result"].get("publish_requested"):
                offline.check()
                self.publish_ready(root, publisher, offline)
                return True
            index = publisher.base_index()
            from image_search.embedding.index import load_index

            active = publisher.active()
            from image_search.retrieval.settings import RetrievalSettings

            _, _, existing = load_index(
                collection=active["vector_index"].get(
                    "collection", RetrievalSettings().qdrant_collection
                )
            )
            from image_search.baseline.records import REQUIRED_COLUMNS

            known = {
                (r["entity_id"], r["image_url"]): r
                for p in existing.payloads.values()
                for r in p["records"]
            }
            existing.client.close()
            embedding = EmbeddingSettings()
            stage = f"image_search_import_{root['id'].hex}"
            if not self.client.collection_exists(stage):
                self.client.create_collection(
                    stage,
                    vectors_config=models.VectorParams(
                        size=index["shape"][1], distance=models.Distance.COSINE
                    ),
                )
            with self.engine.connect() as conn:
                items = [
                    dict(r)
                    for r in conn.execute(
                        sa.select(jobs).where(
                            jobs.c.parent_id == root["id"],
                            jobs.c.type == "csv_item",
                            jobs.c.status.in_(["pending", "running"]),
                        )
                    ).mappings()
                ]
            ready_records, offset = [], None
            if graph_enabled:
                while True:
                    points, offset = self.client.scroll(
                        stage, limit=256, offset=offset, with_payload=True, with_vectors=False
                    )
                    ready_records.extend(p.payload["record"] for p in points)
                    if offset is None:
                        break
                with self.engine.connect() as conn:
                    unchanged = list(
                        conn.scalars(
                            sa.select(jobs.c.payload).where(
                                jobs.c.parent_id == root["id"],
                                jobs.c.status == "skipped",
                                jobs.c.result["stage"].as_string() == "unchanged",
                            )
                        )
                    )
                for payload in unchanged:
                    row = payload["record"]
                    prior = known.get((row.get("entity_id"), row.get("image_url")))
                    if prior:
                        ready_records.append(prior)
                graph_stream = ImageGraphStream(offline, ready_records, progress=stages)
            ready_ids = {r["record_id"] for r in ready_records}

            def encode_batch(value):
                prepared, reused = value
                if prepared:
                    self.encode(prepared, stage, index, embedding)
                if graph_stream:
                    graph_stream.submit([data["record"] for _, data in prepared] + reused)

            image_queue = StageQueue("embedding", encode_batch, stages, offline.check)
            downloads = Downloads(
                lambda item: self.prepare(item, root), self.settings.import_download_workers
            )

            def already_done(item):
                """ "staged", the unchanged prior record, or None when it must be downloaded."""
                if "import-" + item["payload"]["source_key"] in ready_ids:
                    return "staged"
                incoming = item["payload"]["record"]
                prior = known.get((incoming["entity_id"], incoming["image_url"]))
                if prior and all(
                    incoming.get(k, "") == str(prior.get(k) or "") for k in REQUIRED_COLUMNS
                ):
                    return prior
                return None

            def before_batch(start):
                image_queue.check_health()
                if graph_stream:
                    graph_stream.check()
                offline.progress(
                    "images_graph" if graph_stream else "images",
                    images={"processed_this_run": start, "remaining_items": len(items)},
                )

            def starting(item):
                self.update(item["id"], status="running", attempts=item["attempts"] + 1)
                stages.update("download", str(item["id"]), "running", 1)

            # Downloads run ahead in threads; results and state updates stay in this order.
            for batch in downloads.batches(
                items, embedding.batch_size, already_done, before_batch, starting
            ):
                prepared, reused = [], []
                for item, done, outcome in batch:
                    key = str(item["id"])
                    if outcome is None:
                        if done == "staged":
                            self.update(item["id"], status="running", result={"stage": "staged"})
                        else:
                            self.update(item["id"], status="skipped", result={"stage": "unchanged"})
                            reused.append(done)
                        continue
                    data, error, seconds = outcome
                    if error is not None:
                        self.item_error(item, error)
                        stages.update("download", key, "failed", 1, seconds, error)
                    else:
                        prepared.append((item, data))
                        stages.update("download", key, "completed", 1, seconds)
                if prepared or reused:
                    image_queue.put(
                        [str(item["id"]) for item, _ in prepared]
                        + ["unchanged:" + row["record_id"] for row in reused],
                        (prepared, reused),
                        len(prepared) + len(reused),
                    )
            try:
                image_queue.finish()
            finally:
                if graph_stream:
                    graph_stream.finish()
            offline.check()
            offline.progress("ready_to_publish", publish_ready=True, publish_requested=False)
            self.update(root["id"], status="retry_wait", last_error=None)
        except PipelinePaused as error:
            action = offline.control()
            with self.engine.begin() as conn:
                current = conn.scalar(sa.select(jobs.c.result).where(jobs.c.id == root["id"]))
                conn.execute(
                    jobs.update()
                    .where(jobs.c.id == root["id"])
                    .values(
                        status="cancelled" if action == "cancel" else "retry_wait",
                        result={**current, "pause_reason": str(error)},
                        last_error=None,
                    )
                )
        except Exception as error:
            # Staging checkpoints remain; retry root can finish publication after dependency repair.
            logging.getLogger(__name__).exception("Import %s failed", root["id"])
            if root["result"].get("publish_requested"):
                # Retry publication requires another explicit admin action.
                with self.engine.begin() as conn:
                    result = conn.scalar(sa.select(jobs.c.result).where(jobs.c.id == root["id"]))
                    conn.execute(
                        jobs.update()
                        .where(jobs.c.id == root["id"])
                        .values(
                            result={**result, "publish_requested": False, "stage": "publish_failed"}
                        )
                    )
            self.update(
                root["id"],
                status="failed",
                last_error=f"Xử lý chưa hoàn tất ({type(error).__name__}). Có thể thử lại.",
            )
        finally:
            if downloads is not None:
                downloads.close()
            if image_queue is not None:
                image_queue.close()
            if graph_stream is not None:
                graph_stream.close()
            with self.engine.begin() as conn:
                active = (
                    conn.execute(
                        sa.select(search_configs)
                        .where(search_configs.c.status == "active")
                        .with_for_update()
                    )
                    .mappings()
                    .one()
                )
                gate = dict(active["maintenance"])
                if gate.get("import_id") == str(root["id"]):
                    gate.pop("import_id", None)
                    gate["writes_blocked"] = False
                    conn.execute(
                        search_configs.update()
                        .where(search_configs.c.id == active["id"])
                        .values(maintenance=gate)
                    )
        return True

    def publish_ready(self, root, publisher, offline):
        if not root["result"].get("publish_ready"):
            raise ValueError("Lượt nhập chưa sẵn sàng công bố")
        offline.progress("publishing")
        publisher.publish(f"image_search_import_{root['id'].hex}")
        with self.engine.connect() as conn:
            failed = conn.scalar(
                sa.select(sa.func.count())
                .select_from(jobs)
                .where(jobs.c.parent_id == root["id"], jobs.c.status == "failed")
            )
        offline.progress(
            "completed",
            publish_ready=False,
            publish_requested=False,
            publication=(
                "images_and_graph_published"
                if root["payload"].get("graph", {}).get("enabled")
                else "images_published"
            ),
            completed_with_errors=bool(failed),
        )
        self.update(root["id"], status="succeeded", last_error=None)

    def prepare(self, item, root):
        folder = self.settings.storage_root / "imports" / str(root["id"])
        folder.mkdir(parents=True, exist_ok=True)
        checkpoint = folder / f"{item['id']}.json"
        if checkpoint.exists():
            return json.loads(checkpoint.read_text())
        row = item["payload"]["record"]
        with httpx.Client(
            timeout=30,
            trust_env=False,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": row.get("page_url") or row["image_url"],
            },
        ) as client:
            data = fetch_bytes(client, row["image_url"], 25 * 1024 * 1024)
        iid = hashlib.sha256(data).hexdigest()
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ("JPEG", "PNG", "WEBP") or getattr(image, "is_animated", False):
                raise ValueError("Chỉ nhận JPEG, PNG, WebP tĩnh")
            if image.width * image.height > 40_000_000:
                raise ValueError("Ảnh vượt giới hạn 40 megapixel")
            extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[image.format]
            image.load()
            rotated = ImageOps.exif_transpose(image).convert("RGB")
        # Parallel downloads may yield identical bytes: write aside, then rename atomically.
        path = folder / f"{iid}.{extension}"
        partial = folder / f".{item['id']}.media.tmp"
        partial.write_bytes(data)
        partial.replace(path)
        thumb = folder / "thumbnails" / f"{iid}.jpg"
        thumb.parent.mkdir(parents=True, exist_ok=True)
        width, height = rotated.size
        rotated.thumbnail((640, 480))
        partial = thumb.parent / f".{item['id']}.thumb.tmp"
        rotated.save(partial, "JPEG", quality=82)
        partial.replace(thumb)
        rotated.close()
        record = {
            **row,
            "record_id": "import-" + item["payload"]["source_key"],
            "image_id": iid,
            "download_status": "success",
            "local_path": str(path.resolve()),
            "actual_width": width,
            "actual_height": height,
        }
        result = {
            "record": record,
            "image": {"image_id": iid, "local_path": str(path.resolve())},
            "collection_id": root["payload"]["collection_id"],
        }
        temporary = checkpoint.with_suffix(".tmp")
        temporary.write_text(json.dumps(result, ensure_ascii=False))
        temporary.replace(checkpoint)
        return result

    def encode(self, prepared, stage, index, embedding):
        import torch

        pending = []
        for item, data in prepared:
            points = self.client.retrieve(stage, [point_id(str(item["id"]))])
            if points:
                self.update(item["id"], status="running", result={"stage": "staged"})
            else:
                pending.append((item, data))
        if not pending:
            return
        if self.model is None:
            self.model, self.processor = load_encoder(
                index["config"]["model"],
                index["config"]["revision"],
                embedding.cache_dir,
                embedding.threads,
            )
        if processor_hash(self.processor) != index["processor_sha256"]:
            raise ValueError("Processor khác index đang phục vụ")
        decoded = []
        try:
            for _, data in pending:
                with Image.open(data["image"]["local_path"]) as image:
                    decoded.append(image.convert("RGB"))
            inputs = self.processor(images=decoded, return_tensors="pt")
            with torch.inference_mode():
                vectors = normalize(self.model.get_image_features(**inputs).cpu().numpy())
            self.client.upsert(
                stage,
                [
                    models.PointStruct(
                        id=point_id(str(item["id"])),
                        vector=vector.tolist(),
                        payload=data,
                    )
                    for (item, data), vector in zip(pending, vectors, strict=True)
                ],
                wait=True,
            )
            for item, _ in pending:
                self.update(item["id"], result={"stage": "staged"})
        finally:
            for image in decoded:
                image.close()

    def item_error(self, item, error):
        permanent = isinstance(error, (ValueError, Image.DecompressionBombError))
        self.update(
            item["id"],
            status="failed",
            last_error="Ảnh/URL không hợp lệ."
            if permanent
            else "Tải ảnh thất bại. Có thể thử lại.",
            result={"stage": "download", "retryable": not permanent},
        )
