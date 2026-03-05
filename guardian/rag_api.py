"""RAG API, request-scoped measurements and bounded-cost evaluation views."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import rag

router = APIRouter(prefix="/v1/rag", tags=["RAG"])
logger = logging.getLogger(__name__)
ollama_slots = threading.BoundedSemaphore(2)

# The offline core can also be exercised from a Python installation without exporters.
try:
    from prometheus_client import Counter, Histogram
except ImportError:
    REQUESTS = None
else:
    LABELS = ("backend", "prompt_version")
    REQUESTS = Counter("modelguardian_rag_requests", "RAG queries", LABELS + ("outcome",))
    LATENCY = Histogram("modelguardian_rag_latency_seconds", "End-to-end RAG query duration", LABELS)
    TOKENS = Counter("modelguardian_rag_tokens", "Provider-reported model tokens", LABELS + ("direction",))
    GROUND = Histogram(
        "modelguardian_rag_groundedness",
        "Answer lexical evidence coverage",
        LABELS,
        buckets=(0, 0.25, 0.5, 0.75, 0.9, 1),
    )

try:
    from opentelemetry import trace
except ImportError:
    trace = None


class Query(BaseModel):
    question: str = Field(min_length=1, max_length=1200)
    prompt_version: Literal["v1", "v2"] = "v2"
    backend: Literal["extractive", "ollama"] = "extractive"


class EvaluationRow(BaseModel):
    backend: Literal["extractive", "ollama"]
    model: str
    prompt_version: Literal["v1", "v2"]
    prompt_sha256: str
    recall_at_k: float = Field(ge=0, le=1)
    mrr: float = Field(ge=0, le=1)
    groundedness: float | None = Field(ge=0, le=1)
    task_success: float = Field(ge=0, le=1)
    mean_latency_ms: float = Field(ge=0, allow_inf_nan=False)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    token_source: Literal["no_model_tokens", "provider"]
    answered_cases: int = Field(ge=0)
    cases: int = Field(gt=0)
    retrieval_k: int = Field(gt=0)


@lru_cache(maxsize=1)
def _langfuse():
    keys = [os.getenv(key) for key in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL")]
    if not all(keys):
        if any(keys[:2]):
            logger.warning("Set both Langfuse keys and an explicit endpoint to enable RAG tracing")
        return None
    try:
        from langfuse import Langfuse
        from opentelemetry.sdk.trace import TracerProvider

        return Langfuse(
            public_key=keys[0], secret_key=keys[1], base_url=keys[2], tracer_provider=TracerProvider()
        )
    except Exception:
        logger.warning("Langfuse initialization failed; RAG tracing is degraded")
        return None


def _observation(request):
    client = _langfuse()
    if client is None:
        return None
    model = os.getenv("OLLAMA_MODEL") if request.backend == "ollama" else "sentence-selector-v1"
    try:
        return client.start_observation(
            name="rag.query",
            as_type="generation" if request.backend == "ollama" else "span",
            model=model if request.backend == "ollama" else None,
            metadata={"prompt_version": request.prompt_version, "backend": request.backend},
        )
    except Exception:
        logger.warning("Langfuse observation unavailable")
        return None


def _finish_observation(observation, result):
    if observation is None:
        return
    try:
        if result is None:
            observation.update(level="ERROR", status_message="request failed")
        else:
            fields = {
                "metadata": {
                    "prompt_sha256": result["prompt_sha256"],
                    "corpus": result["corpus"],
                    "retrieved_doc_ids": result["retrieved"],
                    "groundedness": result["groundedness"],
                    "generation_called": result["generation_called"],
                }
            }
            if result["generation_called"]:
                fields["usage_details"] = {"input": result["input_tokens"], "output": result["output_tokens"]}
            observation.update(**fields)
    except Exception:
        logger.warning("Langfuse update failed")
    finally:
        try:
            observation.end()
        except Exception:
            logger.warning("Langfuse completion failed")


@router.post("/query")
def ask(request: Query):
    if not request.question.strip():
        raise HTTPException(422, "Supply a nonempty question")
    if request.backend == "ollama" and not ollama_slots.acquire(blocking=False):
        raise HTTPException(429, "Local generation is busy")
    labels = (request.backend, request.prompt_version)
    started = time.perf_counter()
    result, observation = None, None
    try:
        span_manager = (
            trace.get_tracer(__name__).start_as_current_span("rag.query") if trace else nullcontext()
        )
        with span_manager as span:
            observation = _observation(request)
            result = rag.query(request.question, request.prompt_version, request.backend)
            if span:
                span.set_attribute("rag.model", result["model"])
                span.set_attribute("rag.prompt_version", request.prompt_version)
                span.set_attribute("rag.prompt_sha256", result["prompt_sha256"])
                span.set_attribute("rag.input_tokens", result["input_tokens"])
                span.set_attribute("rag.output_tokens", result["output_tokens"])
                ctx = span.get_span_context()
                if ctx.is_valid:
                    result["trace_id"] = format(ctx.trace_id, "032x")
            if REQUESTS is not None:
                TOKENS.labels(*labels, "input").inc(result["input_tokens"])
                TOKENS.labels(*labels, "output").inc(result["output_tokens"])
                if result["groundedness"] is not None:
                    GROUND.labels(*labels).observe(result["groundedness"])
            return result
    except rag.BackendError as error:
        raise HTTPException(503, str(error)) from error
    finally:
        if request.backend == "ollama":
            ollama_slots.release()
        _finish_observation(observation, result)
        if REQUESTS is not None:
            REQUESTS.labels(*labels, "success" if result is not None else "error").inc()
            LATENCY.labels(*labels).observe(time.perf_counter() - started)


@lru_cache(maxsize=1)
def _baseline_report():
    return rag.evaluate()


@router.get("/evaluations")
def evaluations():
    report = _baseline_report()
    artifact = os.getenv("RAG_EVALUATIONS_FILE")
    if not artifact:
        return report
    try:
        extra = json.loads(Path(artifact).read_text(encoding="utf-8"))
        for key in ("dataset", "dataset_sha256", "corpus_sha256"):
            if extra[key] != report[key]:
                raise ValueError("Evaluation fixture mismatch")
        rows = [EvaluationRow.model_validate(row) for row in extra["results"]]
        by_version = {row["prompt_version"]: row for row in report["results"]}
        if sorted(row.prompt_version for row in rows) != sorted(by_version):
            raise ValueError("Expected both prompt versions")
        for row in rows:
            expected = by_version[row.prompt_version]
            if (
                row.backend != "ollama"
                or row.token_source != "provider"
                or row.prompt_sha256 != expected["prompt_sha256"]
                or row.cases != expected["cases"]
                or row.retrieval_k != expected["retrieval_k"]
                or row.answered_cases > row.cases
            ):
                raise ValueError("Evaluation configuration mismatch")
    except (ValueError, TypeError, OSError, KeyError) as error:
        raise HTTPException(503, "Configured RAG evaluation file is unavailable or incompatible.") from error
    return {**report, "results": report["results"] + [row.model_dump() for row in rows]}
