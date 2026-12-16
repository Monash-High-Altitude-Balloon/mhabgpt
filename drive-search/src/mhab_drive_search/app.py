from __future__ import annotations

import asyncio
import logging
import threading
import time
from importlib.metadata import PackageNotFoundError, version as package_version
import json
from pathlib import Path
import secrets
from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import StreamingResponse
import httpx

from .answer import (
    AnswerError,
    AnswerPipeline,
    AnswerSettings,
    LLMClient,
    get_answer_settings,
)

from .auth import AuthenticationError, OAuthManager, TokenStore
from .drive import DriveAccessError
from .schemas import (
    AnswerRequest,
    CandidateRequest,
    CandidateResponse,
    HealthResponse,
    RetrieveRequest,
    RetrieveResponse,
    SelectedRetrieveRequest,
)
from .service import InvalidSelectionError, RetrievalService
from .settings import TOKEN_PATH, Settings, get_settings


def _app_version() -> str:
    try:
        return package_version("mhab-drive-search")
    except PackageNotFoundError:
        here = Path(__file__).resolve()
        for parent_index in (1, 3):
            if parent_index < len(here.parents):
                version_file = here.parents[parent_index] / "VERSION"
                if version_file.is_file():
                    return version_file.read_text(encoding="utf-8").strip() or "0.0.0"
        return "0.0.0"


app = FastAPI(
    title="MHAB-GPT Google Drive Search",
    description="Live, read-only retrieval from the configured MHAB Google Drive folder.",
    version=_app_version(),
)
bearer = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)

# Seconds between progress snapshots on /answer/stream when nothing changes.
ANSWER_HEARTBEAT_SECONDS = 10.0


def _answer_configured() -> bool | None:
    try:
        return get_answer_settings().configured
    except Exception:
        return False


def _llm_http_client(settings: AnswerSettings) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(settings.timeout_seconds))


def _objects() -> tuple[Settings, OAuthManager, RetrievalService]:
    settings = get_settings()
    oauth = OAuthManager(settings.client_secrets_path, TokenStore(TOKEN_PATH))
    service = getattr(app.state, "retrieval_service", None)
    if service is None:
        service = RetrievalService(settings, oauth)
        app.state.retrieval_service = service
    return settings, oauth, service


def require_service_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> None:
    settings = get_settings()
    if not settings.service_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="the sidecar service token has not been configured",
        )
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not secrets.compare_digest(credentials.credentials, settings.service_token)
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid service token")


@app.get("/health", response_model=HealthResponse, tags=["operations"])
def health() -> HealthResponse:
    settings, oauth, service = _objects()
    extra = {"version": app.version, "answer_configured": _answer_configured()}
    configured = settings.client_secrets_path.is_file() and bool(settings.service_token)
    authorized = oauth.token_store.exists()
    if service.root_verified:
        return HealthResponse(status="ready", authorized=True, root_verified=True, **extra)
    if not configured:
        return HealthResponse(
            status="configuration_required",
            authorized=authorized,
            root_verified=False,
            detail="run init-config and set the OAuth client path",
            **extra,
        )
    if not authorized:
        return HealthResponse(
            status="authorization_required",
            authorized=False,
            root_verified=False,
            detail="run the documented Drive authorization command",
            **extra,
        )
    return HealthResponse(
        status="verification_pending",
        authorized=True,
        root_verified=False,
        detail="the root is verified on the first retrieval or with the verify command",
        **extra,
    )


@app.post(
    "/retrieve",
    response_model=RetrieveResponse,
    dependencies=[Depends(require_service_token)],
    tags=["retrieval"],
)
async def retrieve(request: RetrieveRequest) -> RetrieveResponse:
    _, _, service = _objects()
    try:
        return await asyncio.to_thread(service.retrieve, request.query.strip())
    except AuthenticationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except DriveAccessError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.post(
    "/retrieve/stream",
    dependencies=[Depends(require_service_token)],
    tags=["retrieval"],
)
async def retrieve_stream(request: RetrieveRequest) -> StreamingResponse:
    """Stream standards-based SSE progress followed by one retrieval result."""
    _, _, service = _objects()
    query = request.query.strip()
    return _streaming_response(lambda progress: service.retrieve(query, progress))


@app.post(
    "/candidates",
    response_model=CandidateResponse,
    dependencies=[Depends(require_service_token)],
    tags=["retrieval"],
)
async def candidates(request: CandidateRequest) -> CandidateResponse:
    _, _, service = _objects()
    try:
        return await asyncio.to_thread(
            service.get_candidates,
            request.queries,
            request.limit,
            request.exclude_file_ids,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except DriveAccessError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.post(
    "/candidates/stream",
    dependencies=[Depends(require_service_token)],
    tags=["retrieval"],
)
async def candidates_stream(request: CandidateRequest) -> StreamingResponse:
    _, _, service = _objects()
    return _streaming_response(
        lambda progress: service.get_candidates(
            request.queries,
            request.limit,
            request.exclude_file_ids,
            progress,
        )
    )


@app.post(
    "/retrieve/selected",
    response_model=RetrieveResponse,
    dependencies=[Depends(require_service_token)],
    tags=["retrieval"],
)
async def retrieve_selected(request: SelectedRetrieveRequest) -> RetrieveResponse:
    _, _, service = _objects()
    try:
        return await asyncio.to_thread(
            service.retrieve_selected,
            request.query.strip(),
            request.file_ids,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except DriveAccessError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except InvalidSelectionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.post(
    "/retrieve/selected/stream",
    dependencies=[Depends(require_service_token)],
    tags=["retrieval"],
)
async def retrieve_selected_stream(request: SelectedRetrieveRequest) -> StreamingResponse:
    _, _, service = _objects()
    return _streaming_response(
        lambda progress: service.retrieve_selected(
            request.query.strip(), request.file_ids, progress
        )
    )


@app.post(
    "/answer/stream",
    dependencies=[Depends(require_service_token)],
    tags=["answer"],
)
async def answer_stream(request: AnswerRequest) -> StreamingResponse:
    """Grounded answer: progress snapshots, then one answer or one error."""
    drive_settings, _, service = _objects()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    started = time.monotonic()
    state: dict[str, Any] = {"phase": "starting"}

    def snapshot() -> dict[str, Any]:
        return {"type": "progress", **state, "elapsed_seconds": int(time.monotonic() - started)}

    def apply(event: dict[str, Any]) -> None:
        state.update({key: value for key, value in event.items() if key != "type"})
        queue.put_nowait(snapshot())

    loop_thread = threading.get_ident()

    def report_progress(event: dict[str, Any]) -> None:
        # Keep event order: apply directly on the loop, hand off from workers.
        if threading.get_ident() == loop_thread:
            apply(dict(event))
        else:
            loop.call_soon_threadsafe(apply, dict(event))

    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(ANSWER_HEARTBEAT_SECONDS)
            queue.put_nowait(snapshot())

    async def run() -> None:
        try:
            answer_settings = get_answer_settings()
        except Exception:
            queue.put_nowait(
                {"type": "error", "code": "not_configured", "detail": "invalid model gateway settings"}
            )
            return
        async with _llm_http_client(answer_settings) as http_client:
            pipeline = AnswerPipeline(
                drive_settings, answer_settings, service, LLMClient(answer_settings, http_client)
            )
            try:
                result = await pipeline.run(
                    request.messages, report_progress, request.context, request.search
                )
            except AnswerError as exc:
                queue.put_nowait({"type": "error", "code": exc.code, "detail": str(exc), **exc.extra})
            except Exception:
                logger.exception("The answer pipeline failed")
                queue.put_nowait(
                    {"type": "error", "code": "internal_error", "detail": "the answer pipeline failed"}
                )
            else:
                queue.put_nowait({"type": "answer", **result.model_dump(mode="json")})

    async def events():
        queue.put_nowait(snapshot())
        task = asyncio.create_task(run())
        beat = asyncio.create_task(heartbeat())
        try:
            while True:
                event = await queue.get()
                yield f"data: {json.dumps(event, ensure_ascii=False, separators=(',', ':'))}\n\n"
                if event["type"] in {"answer", "error"}:
                    break
        finally:
            beat.cancel()
            if not task.done():
                task.cancel()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _streaming_response(
    operation: Callable[[Callable[[dict[str, Any]], None]], Any],
) -> StreamingResponse:
    """Expose a blocking service operation as a small SSE progress stream."""
    event_queue: asyncio.Queue[dict] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def report_progress(progress_event: dict) -> None:
        loop.call_soon_threadsafe(
            event_queue.put_nowait,
            {
                "type": "progress",
                **progress_event,
            },
        )

    async def run_operation() -> None:
        try:
            result = await asyncio.to_thread(operation, report_progress)
            await event_queue.put(
                {"type": "result", "data": result.model_dump(mode="json")}
            )
        except AuthenticationError as exc:
            await event_queue.put({"type": "error", "detail": str(exc), "status_code": 503})
        except DriveAccessError as exc:
            await event_queue.put({"type": "error", "detail": str(exc), "status_code": 502})
        except (InvalidSelectionError, ValueError) as exc:
            await event_queue.put({"type": "error", "detail": str(exc), "status_code": 400})
        except Exception:
            await event_queue.put(
                {"type": "error", "detail": "retrieval failed", "status_code": 500}
            )

    async def events():
        task = asyncio.create_task(run_operation())
        try:
            while True:
                event = await event_queue.get()
                yield f"data: {json.dumps(event, ensure_ascii=False, separators=(',', ':'))}\n\n"
                if event["type"] in {"result", "error"}:
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
