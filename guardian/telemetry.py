import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter, Histogram


HTTP = Counter("guardian_http_requests", "Completed API requests", ["method", "route", "status"])
REQUESTS = Counter("guardian_inference_requests", "Routed inference attempts", ["model_version", "outcome"])
LATENCY = Histogram(
    "guardian_inference_duration_seconds", "Model lookup and execution time", ["model_version"]
)
ALERTS = Counter("guardian_drift_alerts", "Alerting monitoring windows observed", ["reason"])
JOBS = Counter("guardian_worker_runs", "Automation task outcomes", ["action", "outcome"])
TRACER = trace.get_tracer("modelguardian")
_provider = None


def configure():
    global _provider
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not endpoint or _provider:
        return _provider
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    provider = TracerProvider(
        resource=Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", "guardian-api")})
    )
    url = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or endpoint.rstrip("/") + "/v1/traces"
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=url)))
    trace.set_tracer_provider(provider)
    _provider = provider
    return provider
