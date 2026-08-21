from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter
from time import sleep
from typing import Protocol
from uuid import uuid4

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles

from app.experiment_auth import create_access_token, decode_access_token
from app.experiment_schemas import (
    AlertResponse,
    ApprovalDecisionRequest,
    DemoResetResponse,
    EvaluationResponse,
    ExperimentResponse,
    InvestigationResponse,
    InvestigationFeedbackRequest,
    InvestigationFeedbackResponse,
    LoginRequest,
    TokenResponse,
    UserResponse,
)
from app.experiment_store import ExperimentStore, UserRecord
from app.investigation_service import (
    ApprovalConflictError,
    InvestigationService,
    InvestigationVersionConflictError,
)
from app.model_backend import ModelBackend, ModelBackendConfig
from app.incident_memory import IncidentMemoryIndex, MemoryIndexBackend
from app.knowledge_retrieval import deterministic_dense_encoder, overlap_reranker
from app.memory_index import QdrantIncidentMemoryIndex
from app.outbox import InlineOutboxJobQueue, OutboxDispatcher, OutboxJobQueue
from app.persistent_memory import PersistentIncidentMemoryRepository
from app.policy_runtime import InvestigationPolicyRouter
from app.readiness import ReadinessProbe, ReadinessReport
from app.runbook_index import (
    BgeM3DenseEncoder,
    BgeRunbookReranker,
    QdrantRunbookIndex,
    RunbookIndexReadiness,
    qdrant_client,
)
from app.observability import (
    APPROVAL_DECISIONS,
    INVESTIGATIONS,
    POLICY_DEGRADATIONS,
    log_request,
    observe_http,
)
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest


class ReadinessProbeLike(Protocol):
    def check(self) -> ReadinessReport: ...


def create_experiment_app(
    *,
    database_url: str,
    jwt_secret: str,
    demo_mode: bool,
    static_directory: Path | None = None,
    agent_policy: str = "llm",
    iql_checkpoint: Path | None = None,
    llm_required: bool = True,
    llm_provider: str = "deepseek",
    llm_api_key: str = "",
    llm_api_base: str = "https://api.deepseek.com",
    llm_model: str = "deepseek-chat",
    llm_timeout_seconds: float = 20.0,
    llm_max_transport_retries: int = 2,
    model_backend: ModelBackend | None = None,
    redis_url: str = "",
    qdrant_url: str = "http://qdrant:6333",
    runbook_alias: str = "forensics_runbooks",
    runbook_required: bool = False,
    runbook_dense_model: str = "BAAI/bge-m3",
    runbook_dense_dimension: int = 1024,
    runbook_reranker_enabled: bool = True,
    runbook_reranker_model: str = "BAAI/bge-reranker-base",
    runbook_reranker_model_dir: Path = Path("/models"),
    runbook_reranker_device: str = "cpu",
    runbook_reranker_batch_size: int = 2,
    runbook_reranker_max_length: int = 1024,
    runbook_rerank_top_k: int = 10,
    runbook_rerank_min_margin: float = 0.0,
    runbook_reranker_fail_open: bool = True,
    memory_collection: str = "forensics_memories",
    memory_dense_model: str = "BAAI/bge-m3",
    memory_dense_dimension: int = 1024,
    memory_index: MemoryIndexBackend | None = None,
    auto_create_schema: bool | None = None,
    synthetic_seed_on_start: bool | None = None,
    readiness_probe: ReadinessProbeLike | None = None,
    outbox_job_queue: OutboxJobQueue | None = None,
) -> FastAPI:
    if agent_policy not in {"heuristic", "iql", "llm"}:
        raise ValueError(f"Unsupported AGENT_POLICY: {agent_policy}")
    store = ExperimentStore(database_url)
    model_config = ModelBackendConfig(
        provider=llm_provider,
        api_key=llm_api_key,
        api_base=llm_api_base,
        model=llm_model,
        timeout_seconds=llm_timeout_seconds,
        max_transport_retries=llm_max_transport_retries,
    )
    resolved_knowledge_index = (
        None
        if demo_mode
        else QdrantRunbookIndex(
            client=qdrant_client(qdrant_url),
            alias=runbook_alias,
            dense_encoder=BgeM3DenseEncoder(
                model_name=runbook_dense_model,
                dimension=runbook_dense_dimension,
            ),
            reranker=(
                BgeRunbookReranker(
                    model_name=runbook_reranker_model,
                    model_dir=runbook_reranker_model_dir,
                    device=runbook_reranker_device,
                    batch_size=runbook_reranker_batch_size,
                    max_length=runbook_reranker_max_length,
                )
                if runbook_reranker_enabled
                else None
            ),
            rerank_top_k=runbook_rerank_top_k,
            rerank_min_margin=runbook_rerank_min_margin,
            reranker_fail_open=runbook_reranker_fail_open,
        )
    )
    policy_router = InvestigationPolicyRouter(
        iql_checkpoint=iql_checkpoint,
        llm_api_key=llm_api_key,
        llm_api_base=llm_api_base,
        llm_model=llm_model,
        llm_provider=llm_provider,
        llm_timeout_seconds=llm_timeout_seconds,
        llm_max_transport_retries=llm_max_transport_retries,
        model_backend=model_backend,
        knowledge_index=resolved_knowledge_index,
    )
    resolved_memory_index = memory_index or (
        IncidentMemoryIndex(
            dense_encoder=deterministic_dense_encoder,
            reranker=lambda prompt, memories: overlap_reranker(
                prompt,
                [item.text for item in memories],
            ),
        )
        if demo_mode
        else QdrantIncidentMemoryIndex(
            client=qdrant_client(qdrant_url),
            collection_name=memory_collection,
            dense_encoder=BgeM3DenseEncoder(
                model_name=memory_dense_model,
                dimension=memory_dense_dimension,
            ),
            reranker=lambda prompt, memories: overlap_reranker(
                prompt,
                [item.text for item in memories],
            ),
        )
    )
    memory_repository = PersistentIncidentMemoryRepository(store, index=resolved_memory_index)
    investigation_service = InvestigationService(
        store,
        memory_repository=memory_repository,
        policy_router=policy_router,
    )
    outbox_dispatcher = OutboxDispatcher(store, investigation_service)
    if outbox_job_queue is not None:
        resolved_outbox_job_queue = outbox_job_queue
    elif demo_mode:
        resolved_outbox_job_queue = InlineOutboxJobQueue(outbox_dispatcher)
    else:
        from app.celery_worker import CeleryOutboxJobQueue

        resolved_outbox_job_queue = CeleryOutboxJobQueue(redis_url)
    resolved_runbook_readiness = (
        RunbookIndexReadiness(
            client=qdrant_client(qdrant_url, timeout=1.0),
            alias=runbook_alias,
            expected_dense_dimension=runbook_dense_dimension,
            expected_dense_model=runbook_dense_model,
        )
        if runbook_required
        else None
    )
    resolved_readiness_probe = readiness_probe or ReadinessProbe(
        store,
        redis_url=redis_url,
        require_queue=not demo_mode,
        require_model=llm_required and agent_policy == "llm",
        model_config=model_config,
        require_runbook=runbook_required,
        runbook_readiness=resolved_runbook_readiness,
    )
    bearer = HTTPBearer(auto_error=False)
    should_seed_synthetic_data = demo_mode if synthetic_seed_on_start is None else synthetic_seed_on_start

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if demo_mode if auto_create_schema is None else auto_create_schema:
            store.init_schema()
        if should_seed_synthetic_data:
            store.seed_synthetic_if_empty()
        app.state.store = store
        yield

    app = FastAPI(
        title="Forensics API",
        version="0.3.0",
        description="Synthetic, auditable growth-experiment incident investigation agent.",
        lifespan=lifespan,
    )
    app.state.store = store
    app.state.jwt_secret = jwt_secret
    app.state.demo_mode = demo_mode
    app.state.synthetic_seed_on_start = should_seed_synthetic_data
    app.state.outbox_dispatcher = outbox_dispatcher
    app.state.outbox_job_queue = resolved_outbox_job_queue
    app.state.memory_repository = memory_repository
    app.state.agent_policy = agent_policy
    app.state.readiness_probe = resolved_readiness_probe
    static_dir = static_directory or Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.middleware("http")
    async def trace_middleware(request: Request, call_next):
        started_at = perf_counter()
        request.state.trace_id = request.headers.get("X-Trace-ID") or f"trace_{uuid4().hex[:20]}"
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            route = request.scope.get("route")
            route_path = getattr(route, "path", request.url.path)
            observe_http(request.method, route_path, status_code, started_at)
            log_request(
                trace_id=request.state.trace_id,
                method=request.method,
                route=route_path,
                status_code=status_code,
                duration_ms=(perf_counter() - started_at) * 1000,
            )
        response.headers["X-Trace-ID"] = request.state.trace_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'"
        )
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code = "forbidden" if exc.status_code == 403 else "unauthorized" if exc.status_code == 401 else "request_error"
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": code, "message": str(exc.detail), "trace_id": request.state.trace_id},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "code": "validation_error",
                "message": "Request validation failed",
                "details": list(exc.errors()),
                "trace_id": request.state.trace_id,
            },
        )

    def current_user(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> UserRecord:
        if credentials is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
        try:
            payload = decode_access_token(credentials.credentials, request.app.state.jwt_secret)
        except jwt.PyJWTError as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token") from exc
        user = request.app.state.store.get_user(str(payload.get("sub", "")))
        if not user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown user")
        return user

    def require_roles(*roles: str):
        def dependency(user: UserRecord = Depends(current_user)) -> UserRecord:
            if user.role not in roles:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Role is not allowed")
            return user

        return dependency

    @app.get("/", include_in_schema=False)
    async def root() -> FileResponse:
        return FileResponse(static_dir / "forensics.html")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "forensics", "version": "0.3.0"}

    @app.get("/readyz")
    async def readyz(request: Request) -> JSONResponse:
        report = request.app.state.readiness_probe.check()
        return JSONResponse(
            status_code=200 if report.ready else 503,
            content={
                "status": "ready" if report.ready else "not_ready",
                "service": "forensics",
                "checks": report.checks,
                "trace_id": request.state.trace_id,
            },
        )

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/api/v1/auth/login", response_model=TokenResponse)
    async def login(payload: LoginRequest, request: Request) -> TokenResponse:
        user = request.app.state.store.authenticate(payload.email, payload.password)
        if not user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
        return TokenResponse(access_token=create_access_token(user.id, user.role, request.app.state.jwt_secret))

    @app.get("/api/v1/auth/me", response_model=UserResponse)
    async def me(user: UserRecord = Depends(current_user)) -> UserResponse:
        return UserResponse(id=user.id, email=user.email, display_name=user.display_name, role=user.role)

    @app.get("/api/v1/experiments", response_model=list[ExperimentResponse])
    async def experiments(_: UserRecord = Depends(current_user)) -> list[ExperimentResponse]:
        return [ExperimentResponse.model_validate(item) for item in store.list_experiments()]

    @app.get("/api/v1/alerts", response_model=list[AlertResponse])
    async def alerts(_: UserRecord = Depends(current_user)) -> list[AlertResponse]:
        return [AlertResponse.model_validate(item, from_attributes=True) for item in store.list_alerts()]

    @app.get("/api/v1/evaluations", response_model=list[EvaluationResponse])
    async def evaluations(_: UserRecord = Depends(current_user)) -> list[EvaluationResponse]:
        return [EvaluationResponse.model_validate(item) for item in store.list_evaluations()]

    @app.post(
        "/api/v1/alerts/{alert_id}/investigations",
        response_model=InvestigationResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    async def start_investigation(
        alert_id: str,
        user: UserRecord = Depends(require_roles("analyst", "approver")),
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=4, max_length=160),
    ) -> InvestigationResponse:
        try:
            record = store.create_investigation(alert_id, user.id, idempotency_key, agent_policy)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        resolved_outbox_job_queue.enqueue()
        detail = store.investigation_detail(record.id)
        assert detail is not None
        INVESTIGATIONS.labels(
            policy_requested=detail["policy"],
            policy_used=detail["policy_used"],
        ).inc()
        if detail["degraded"]:
            POLICY_DEGRADATIONS.labels(
                policy_requested=detail["policy"],
                reason_class="unavailable_or_invalid",
            ).inc()
        return InvestigationResponse.model_validate(detail)

    @app.get("/api/v1/investigations/{investigation_id}", response_model=InvestigationResponse)
    async def investigation(investigation_id: str, _: UserRecord = Depends(current_user)) -> InvestigationResponse:
        detail = store.investigation_detail(investigation_id)
        if not detail:
            raise HTTPException(status_code=404, detail="Investigation not found")
        return InvestigationResponse.model_validate(detail)

    @app.get("/api/v1/investigations/{investigation_id}/events")
    async def investigation_events(
        investigation_id: str,
        _: UserRecord = Depends(current_user),
        last_event_id: int = Header(default=0, alias="Last-Event-ID", ge=0),
    ) -> StreamingResponse:
        if not store.get_investigation(investigation_id):
            raise HTTPException(status_code=404, detail="Investigation not found")

        def stream():
            cursor = last_event_id
            while True:
                events = store.list_investigation_events(investigation_id, after_id=cursor)
                for event in events:
                    cursor = event.id
                    payload = json.dumps(event.payload, ensure_ascii=False, separators=(",", ":"))
                    yield f"id: {event.id}\nevent: {event.event_type}\ndata: {payload}\n\n"
                current = store.get_investigation(investigation_id)
                if current is None or current.status in {
                    "awaiting_approval",
                    "needs_human",
                    "completed",
                    "failed",
                }:
                    break
                sleep(0.25)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post(
        "/api/v1/investigations/{investigation_id}/feedback",
        response_model=InvestigationFeedbackResponse,
    )
    async def submit_investigation_feedback(
        investigation_id: str,
        payload: InvestigationFeedbackRequest,
        user: UserRecord = Depends(require_roles("analyst", "approver")),
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=4, max_length=160),
    ) -> InvestigationFeedbackResponse:
        try:
            result = investigation_service.record_feedback(
                investigation_id=investigation_id,
                actor_id=user.id,
                confirmed_root_cause=payload.confirmed_root_cause,
                rating=payload.rating,
                comment=payload.comment,
                idempotency_key=idempotency_key,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        resolved_outbox_job_queue.enqueue()
        return InvestigationFeedbackResponse.model_validate(result)

    @app.post("/api/v1/approvals/{approval_id}/decision", response_model=InvestigationResponse)
    async def decide_approval(
        approval_id: str,
        payload: ApprovalDecisionRequest,
        user: UserRecord = Depends(require_roles("approver")),
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=4, max_length=160),
    ) -> InvestigationResponse:
        try:
            detail = investigation_service.decide_approval(
                approval_id=approval_id,
                actor_id=user.id,
                decision=payload.decision,
                comment=payload.comment,
                expected_version=payload.expected_version,
                idempotency_key=idempotency_key,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ApprovalConflictError, InvestigationVersionConflictError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        resolved_outbox_job_queue.enqueue()
        if payload.decision == "approved":
            detail = store.investigation_detail(detail["id"])
            assert detail is not None
        APPROVAL_DECISIONS.labels(decision=payload.decision).inc()
        return InvestigationResponse.model_validate(detail)

    @app.post("/api/v1/demo/reset", response_model=DemoResetResponse)
    async def reset_demo(
        request: Request,
        _: UserRecord = Depends(require_roles("approver")),
    ) -> DemoResetResponse:
        if not request.app.state.demo_mode:
            raise HTTPException(status_code=404, detail="Demo reset is disabled")
        return DemoResetResponse(experiments=store.reset_demo())

    return app
