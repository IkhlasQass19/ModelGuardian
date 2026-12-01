"""Exercise local HTTP contracts, including real SDK export when integrations are installed."""

import gzip
import importlib.util
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from guardian import rag_api


class LocalReceiver(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        self.server.received.append((self.path, body, self.headers))
        if self.path == "/api/chat":
            payload = {
                "done": True,
                "message": {"content": "Use the internal marker PRIVATE_GENERATION."},
                "prompt_eval_count": 41,
                "eval_count": 7,
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())
        elif self.path in {"/api/public/otel/v1/traces", "/v1/traces"}:
            if self.path == "/api/public/otel/v1/traces":
                self.server.exported.set()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.end_headers()
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass


class WireTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), LocalReceiver)
        self.server.received = []
        self.server.exported = threading.Event()
        thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        url = f"http://127.0.0.1:{self.server.server_port}"
        env = patch.dict(
            os.environ,
            OLLAMA_BASE_URL=url,
            OLLAMA_MODEL="fixture",
            LANGFUSE_BASE_URL=url,
            LANGFUSE_SECRET_KEY="",
            LANGFUSE_PUBLIC_KEY="",
            NO_PROXY="*",
            no_proxy="*",
            OTEL_TRACES_SAMPLER="always_on",
            LANGFUSE_FLUSH_INTERVAL="0.1",
        )
        env.start()
        self.addCleanup(env.stop)
        rag_api._langfuse.cache_clear()
        self.addCleanup(rag_api._langfuse.cache_clear)
        app = FastAPI()
        app.include_router(rag_api.router)
        self.client = TestClient(app)
        self.question = "Who authorizes promotion of PRIVATE_QUESTION?"
        self.body = {"question": self.question, "backend": "ollama"}

    def test_ollama_local_http_contract(self):
        response = self.client.post("/v1/rag/query", json=self.body)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual((result["input_tokens"], result["output_tokens"]), (41, 7))
        self.assertIn("PRIVATE_GENERATION", result["answer"])
        [(path, body, _)] = self.server.received
        self.assertEqual(path, "/api/chat")
        payload = json.loads(body)
        self.assertEqual(payload["model"], "fixture")
        self.assertEqual(payload["options"]["seed"], 17)
        self.assertEqual(json.loads(payload["messages"][1]["content"])["question"], self.question)

    @unittest.skipUnless(
        importlib.util.find_spec("langfuse"), "install integration dependencies for SDK export"
    )
    def test_live_langfuse_sdk_exports_redacted_correlated_generation(self):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor

        with patch.dict(
            os.environ,
            LANGFUSE_PUBLIC_KEY="pk-lf-local-wire-fixture",
            LANGFUSE_SECRET_KEY="sk-lf-local-wire-fixture",
        ):
            provider = TracerProvider()
            self.addCleanup(provider.shutdown)
            otlp_url = f"http://127.0.0.1:{self.server.server_port}/v1/traces"
            provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=otlp_url)))
            with patch.object(rag_api, "trace", SimpleNamespace(get_tracer=provider.get_tracer)):
                response = self.client.post("/v1/rag/query", json=self.body)
            self.assertEqual(response.status_code, 200)
            sdk = rag_api._langfuse()
            self.assertIsNotNone(sdk)
            try:
                self.assertTrue(self.server.exported.wait(timeout=5), "no local OTLP export")
            finally:
                sdk.shutdown()
        trace_id = response.json()["trace_id"]
        received = {path: (body, headers) for path, body, headers in self.server.received}
        self.assertIn(trace_id, received["/api/chat"][1]["traceparent"])
        export = ExportTraceServiceRequest.FromString(received["/api/public/otel/v1/traces"][0])
        spans = [
            span
            for resource in export.resource_spans
            for scope in resource.scope_spans
            for span in scope.spans
        ]
        [generation] = [span for span in spans if span.name == "rag.query"]
        self.assertEqual(generation.trace_id.hex(), trace_id)
        app_export = ExportTraceServiceRequest.FromString(received["/v1/traces"][0])
        [app_span] = [
            span
            for resource in app_export.resource_spans
            for scope in resource.scope_spans
            for span in scope.spans
        ]
        self.assertEqual(app_span.trace_id, generation.trace_id)
        self.assertEqual(app_span.span_id, generation.parent_span_id)
        self.assertNotIn("langfuse.observation.type", str(app_span))
        self.assertNotIn("PRIVATE_QUESTION", str(app_export))
        self.assertNotIn("PRIVATE_GENERATION", str(app_export))
        attributes = {item.key: item.value for item in generation.attributes}
        self.assertEqual(attributes["langfuse.observation.type"].string_value, "generation")
        self.assertIn("41", str(attributes["langfuse.observation.usage_details"]))
        self.assertIn("7", str(attributes["langfuse.observation.usage_details"]))
        self.assertIn("prompt_sha256", str(attributes))
        self.assertNotIn("PRIVATE_QUESTION", str(export))
        self.assertNotIn("PRIVATE_GENERATION", str(export))
