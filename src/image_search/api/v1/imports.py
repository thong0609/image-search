"""Admin CSV upload, validation preview and durable import progress."""

from typing import Annotated, Literal
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, File, Form, Header, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from image_search.adapters.postgres.schema import jobs
from image_search.api.v1.auth import Admin
from image_search.auth.service import fail
from image_search.ingestion.csv_input import MAX_BYTES, parse_csv
from image_search.ingestion.service import Imports

router = APIRouter(prefix="/v1/admin/imports", tags=["imports"])


async def csv_bytes(file):
    if not (file.filename or "").lower().endswith(".csv"):
        fail("INVALID_MANIFEST", "Chọn file .csv UTF-8.", 422)
    data = await file.read(MAX_BYTES + 1)
    await file.close()
    if len(data) > MAX_BYTES:
        fail("INVALID_MANIFEST", "CSV vượt giới hạn 10 MiB.", 422)
    return data


@router.post("/preview")
async def preview(admin: Admin, file: Annotated[UploadFile, File()]):
    try:
        rows = parse_csv(await csv_bytes(file))
    except ValueError as error:
        fail("INVALID_MANIFEST", str(error), 422)
    from collections import Counter

    return {
        "total": len(rows),
        "counts": dict(Counter(r["status"] for r in rows)),
        "errors": [{"line": r["line"], "message": r["error"]} for r in rows if r["error"]],
    }


def check_graph_mode(mode):
    """Fail at submission, not hours later in the worker, when a mode cannot run."""
    from pathlib import Path

    from image_search.graph.offline.extract import Settings
    from image_search.planner.paper.service import PaperSettings

    if not (Path(PaperSettings().stanza_dir) / "vi").is_dir():
        fail("GRAPH_MODE_UNAVAILABLE", "Thiếu model Stanza tiếng Việt cho trích xuất graph.", 422)
    if mode == "hybrid":
        key = Settings().api_key
        if key is None or not key.get_secret_value():
            fail("GRAPH_MODE_UNAVAILABLE", "Chế độ lai cần OPENAI_API_KEY.", 422)


@router.post("", status_code=202)
async def submit(
    request: Request,
    admin: Admin,
    file: Annotated[UploadFile, File()],
    collection_id: Annotated[UUID, Form()],
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
    group_id: Annotated[UUID | None, Form()] = None,
    graph_enabled: Annotated[bool, Form()] = False,
    graph_workers: Annotated[int, Form(ge=1, le=32)] = 16,
    graph_mode: Annotated[Literal["rules", "hybrid"], Form()] = "hybrid",
):
    if graph_enabled:
        check_graph_mode(graph_mode)
    try:
        root = Imports(request.app.state.auth.engine).submit(
            await csv_bytes(file),
            collection_id,
            admin["id"],
            idempotency_key,
            graph={
                "enabled": graph_enabled,
                "workers": graph_workers,
                "mode": graph_mode,
                "filename": file.filename or "data.csv",
            },
            group_id=group_id,
        )
    except ValueError as error:
        fail("INVALID_MANIFEST", str(error), 422)
    return {"import_id": root, "status_url": f"/v1/admin/imports/{root}"}


@router.get("")
def recent(request: Request, admin: Admin):
    with request.app.state.auth.engine.connect() as conn:
        ids = list(
            conn.scalars(
                sa.select(jobs.c.id)
                .where(jobs.c.type == "csv_import")
                .order_by(jobs.c.created_at.desc())
                .limit(30)
            )
        )
    service = Imports(request.app.state.auth.engine)
    return {"items": [service.report(i) for i in ids]}


@router.get("/{root}")
def report(root: UUID, request: Request, admin: Admin):
    return Imports(request.app.state.auth.engine).report(root, True)


class Retry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_ids: list[UUID] = Field(default_factory=list, max_length=100)


@router.post("/{root}/retry", status_code=202)
def retry(root: UUID, body: Retry, request: Request, admin: Admin):
    if len(set(body.item_ids)) != len(body.item_ids):
        fail("JOB_NOT_RETRYABLE", "ID dòng bị trùng.", 422)
    Imports(request.app.state.auth.engine).retry(root, body.item_ids)
    return {"queued_item_count": len(body.item_ids)}


@router.get("/{root}/errors.csv")
def errors(root: UUID, request: Request, admin: Admin):
    import csv
    import io

    rows = Imports(request.app.state.auth.engine).report(root, True)["items"]
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["line", "status", "error"])
    for row in rows:
        if row["error"]:
            writer.writerow([row["line"], row["status"], row["error"]])
    return Response(
        content="\ufeff" + stream.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="import-errors.csv"'},
    )


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(pause|resume|resume_only|publish|cancel)$")


@router.post("/{root}/control", status_code=202)
def control(root: UUID, body: Control, request: Request, admin: Admin):
    service = Imports(request.app.state.auth.engine)
    service.control(root, body.action)
    return service.report(root)


@router.get("/{root}/graph-results")
def graph_results(
    root: UUID,
    request: Request,
    admin: Admin,
    offset: int = 0,
    phase: Literal["extraction", "normalization"] = "extraction",
):
    from image_search.files import read_json

    Imports(request.app.state.auth.engine).report(root)
    if offset < 0:
        fail("INVALID_OFFSET", "offset phải >=0.", 422)
    base = request.app.state.auth.settings.storage_root / "imports" / str(root) / "offline"
    if phase == "extraction":
        folder = base / "stream-extract" / "responses"
        if not folder.exists():
            folder = base / "extract" / "responses"
        paths = sorted(folder.glob("*.json"))
    else:
        paths = sorted((base / "canonical").glob("*/attempts/*.json"))
        if not paths:
            paths = sorted((base / "resolve" / "attempts").glob("*.json"))
    raw = [read_json(p) for p in paths[offset : offset + 10]]
    rows = (
        [{"input": r["input"], "output": r["output"], "usage": r.get("usage", {})} for r in raw]
        if phase == "extraction"
        else [
            {
                "input": r.get("request", {}).get("messages"),
                "output": r.get("raw_response", {}).get("choices"),
                "status": r.get("status", 200),
                "usage": r.get("raw_response", {}).get("usage", {}),
            }
            for r in raw
        ]
    )
    return {
        "total_batches": len(paths),
        "offset": offset,
        "items": rows,
    }


@router.get("/batches/recent")
def recent_batches(request: Request, admin: Admin):
    from image_search.ingestion.tracking import BatchTracking

    return {"items": BatchTracking(request.app.state.auth.engine).recent()}


@router.get("/batches/{batch}")
def batch_report(
    batch: UUID,
    request: Request,
    admin: Admin,
    offset: int = 0,
    status: Literal["all", "failed", "running", "pending", "skipped", "succeeded"] = "failed",
):
    from image_search.ingestion.tracking import BatchTracking

    if offset < 0:
        fail("INVALID_OFFSET", "offset phải >=0.", 422)
    return BatchTracking(request.app.state.auth.engine).report(batch, status, offset)


@router.post("/batches/{batch}/control", status_code=202)
def batch_control(batch: UUID, body: Control, request: Request, admin: Admin):
    from image_search.ingestion.tracking import BatchTracking

    return BatchTracking(request.app.state.auth.engine).control(batch, body.action)
