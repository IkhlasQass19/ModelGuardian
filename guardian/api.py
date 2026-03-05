"""HTTP entry points for the serving, automation and operator identities."""

import secrets
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from opentelemetry import propagate, trace
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from guardian import telemetry, workload
from guardian.control import Conflict, ControlError, Missing
from guardian.rag_api import router as rag_router
from guardian.service import Service


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


Number = Annotated[float, Field(strict=True, ge=-1e100, le=1e100, allow_inf_nan=False)]


class Features(Body):
    signal: Number | None = None
    load: Number | None = None


class Inference(Body):
    features: Features


class Decision(Body):
    reason: str = Field(min_length=3, max_length=500)


class Label(Body):
    label: Annotated[int, Field(strict=True, ge=0, le=1)]


def service(request: Request) -> Service:
    return request.app.state.service


S = Annotated[Service, Depends(service)]
bearer = HTTPBearer(auto_error=False)


def require(identity):
    def authorize(svc: S, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        token = getattr(svc.settings, identity)
        if (
            not token
            or not credentials
            or not secrets.compare_digest(credentials.credentials.encode(), token.encode())
        ):
            raise HTTPException(401, "Valid credentials required", headers={"WWW-Authenticate": "Bearer"})
        return svc.settings.actor if identity == "operator" else identity

    return authorize


Operator = Annotated[str, Depends(require("operator"))]
Automation = Annotated[str, Depends(require("automation"))]


def create_app(instance=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.service = instance or Service()
        provider = telemetry.configure()
        if app.state.service.settings.bootstrap:
            app.state.service.bootstrap()
        yield
        if provider:
            provider.force_flush(timeout_millis=3000)

    api = FastAPI(title="ModelGuardian", version="1.0.0", lifespan=lifespan)
    api.include_router(rag_router)

    @api.middleware("http")
    async def instrument(request: Request, call_next):
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        context = propagate.extract(request.headers)
        with telemetry.TRACER.start_as_current_span(
            "HTTP request", context=context, kind=trace.SpanKind.SERVER
        ) as span:
            status = 500
            try:
                response = await call_next(request)
                status = response.status_code
                response.headers["X-Request-ID"] = request_id
                return response
            finally:
                route = getattr(request.scope.get("route"), "path", "unmatched")
                span.update_name(f"{request.method} {route}")
                span.set_attributes(
                    {
                        "http.request.method": request.method,
                        "http.route": route,
                        "http.response.status_code": status,
                        "guardian.request_id": request_id,
                    }
                )
                if status >= 500:
                    span.set_status(trace.Status(trace.StatusCode.ERROR))
                telemetry.HTTP.labels(request.method, route, str(status)).inc()

    @api.exception_handler(ControlError)
    async def control_error(request, exc):
        code = 404 if isinstance(exc, Missing) else 409 if isinstance(exc, Conflict) else 422
        return JSONResponse({"detail": str(exc)}, status_code=code)

    @api.get("/healthz")
    def healthz():
        return {"status": "alive"}

    @api.get("/readyz")
    def readyz(svc: S):
        try:
            version = svc.store.routing_state()["champion"]
            if version:
                workload.predict(svc.store.model(version)["model"], {})
                return {"status": "ready", "version": version}
        except Exception as exc:
            raise HTTPException(503, "Serving dependency unavailable") from exc
        raise HTTPException(503, "Initial champion is pending")

    @api.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(content=generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})

    @api.get("/v1/status")
    def status(svc: S):
        return svc.status()

    @api.get("/v1/models/{version}")
    def describe(version: str, svc: S):
        payload = svc.store.model(version)
        return {k: v for k, v in payload.items() if k not in {"model", "reference"}} | {
            "version": version,
            "train_sha256": payload["model"]["train_sha256"],
            "features": workload.FEATURES,
        }

    @api.post("/v1/predict")
    def infer(body: Inference, request: Request, svc: S):
        request_id = request.state.request_id
        start = time.perf_counter()
        version, case_id = svc.store.route(request_id)
        features = body.features.model_dump()
        with telemetry.TRACER.start_as_current_span("model.predict") as span:
            span.set_attributes({"guardian.model_version": version, "guardian.request_id": request_id})
            context = span.get_span_context()
            trace_id = trace.format_trace_id(context.trace_id) if context.is_valid else None
            score = prediction = None
            try:
                model = svc.store.model(version)["model"]
                score = workload.predict(model, features)
                prediction = int(score >= 0.5)
            except Exception as exc:
                raise HTTPException(503, "Model temporarily unavailable") from exc
            finally:
                elapsed = time.perf_counter() - start
                failed = prediction is None
                telemetry.REQUESTS.labels(version, "error" if failed else "success").inc()
                telemetry.LATENCY.labels(version).observe(elapsed)
                svc.store.record(
                    request_id,
                    version,
                    case_id,
                    features,
                    prediction,
                    elapsed * 1000,
                    error=failed,
                    probability=score,
                    trace_id=trace_id,
                )
        return {
            "request_id": request_id,
            "version": version,
            "prediction": prediction,
            "probability": score,
            "canary_case": case_id,
            "trace_id": trace_id,
        }

    @api.post("/v1/models/{version}/predict")
    def inspect_model(version: str, body: Inference, svc: S, actor: Operator):
        score = workload.predict(svc.store.model(version)["model"], body.features.model_dump())
        return {"version": version, "prediction": int(score >= 0.5), "probability": score, "diagnostic": True}

    @api.put("/v1/predictions/{request_id}/label")
    def label(request_id: str, body: Label, svc: S, actor: Automation):
        svc.store.label(request_id, body.label)
        return {"request_id": request_id, "label": body.label}

    @api.post("/v1/automation/{action}")
    def automate(action: Literal["train", "monitor"], svc: S, actor: Automation):
        try:
            result = svc.monitor() if action == "monitor" else svc.train_one()
            if action == "monitor":
                for reason in result["report"]["reasons"]:
                    telemetry.ALERTS.labels(reason).inc()
        except Exception:
            telemetry.JOBS.labels(action, "error").inc()
            raise
        failed = result.get("case") and result["case"]["status"] == "failed"
        telemetry.JOBS.labels(action, "error" if failed else "success").inc()
        if action == "train" and failed:
            raise HTTPException(503, f"Training failed for case {result['case']['id']}")
        return result

    @api.get("/v1/cases/{case_id}/evidence")
    def evidence(case_id: str, svc: S, actor: Operator):
        return svc.evidence(case_id)

    @api.post("/v1/cases/{case_id}/{action}")
    def decide(
        case_id: str,
        action: Literal["approve", "reject", "retry", "promote", "rollback"],
        body: Decision,
        svc: S,
        actor: Operator,
    ):
        transition = getattr(svc.store, action)
        return transition(case_id, actor, body.reason)

    return api


app = create_app()
