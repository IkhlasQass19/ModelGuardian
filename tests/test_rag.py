import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from guardian import rag, rag_api


class RagTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(
            os.environ,
            {
                "LANGFUSE_SECRET_KEY": "",
                "LANGFUSE_PUBLIC_KEY": "",
                "RAG_EVALUATIONS_FILE": "",
                "OLLAMA_BASE_URL": "",
                "OLLAMA_MODEL": "",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.app = FastAPI()
        self.app.include_router(rag_api.router)
        self.client = TestClient(self.app)

    def test_query_returns_citation_and_immutable_prompt_digest(self):
        first = rag.query("What exports distributed spans?", "v1")
        second = self.client.post(
            "/v1/rag/query", json={"question": "What exports distributed spans?"}
        ).json()
        self.assertIn("[tracing]", second["answer"])
        self.assertNotEqual(first["prompt_sha256"], second["prompt_sha256"])
        self.assertEqual(second["groundedness"], 1.0)
        self.assertEqual(second["output_tokens"], 0)
        self.assertFalse(second["generation_called"])

    def test_out_of_domain_question_abstains(self):
        result = rag.query("Which birds build ornamental bowers?")
        self.assertEqual(result["answer"], rag.ABSTENTION)
        self.assertEqual(result["retrieved"], [])
        self.assertIsNone(result["groundedness"])

    def test_unsupported_claims_have_lower_coverage(self):
        docs = [{"id": "ops", "text": "Latency histogram"}]
        self.assertLess(rag._groundedness("latency implies universal safety [ops]", docs), 0.5)

    def test_reject_invalid_input(self):
        for body in (
            {"question": " "},
            {"question": "q" * 1201},
            {"question": "q", "backend": "https://unknown.test"},
            {"question": "q", "prompt_version": "v3"},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/v1/rag/query", json=body).status_code, 422)

    def test_evaluation_reuses_fixed_cases_and_does_no_model_io(self):
        with patch("guardian.rag.urlopen", side_effect=AssertionError):
            report = self.client.get("/v1/rag/evaluations").json()
            again = self.client.get("/v1/rag/evaluations").json()
        self.assertEqual(report, again)
        first, second = report["results"]
        self.assertEqual(first["cases"], 11)
        self.assertEqual(first["answered_cases"], 10)
        self.assertEqual(first["recall_at_k"], 1.0)
        self.assertEqual(first["mrr"], 1.0)
        self.assertGreater(second["task_success"], first["task_success"])
        self.assertEqual(second["token_source"], "no_model_tokens")

    def test_missing_local_generator_returns_service_error(self):
        body = {"question": "What restores the previous champion?", "backend": "ollama"}
        self.assertEqual(self.client.post("/v1/rag/query", json=body).status_code, 503)

    def test_ollama_contract_uses_real_counts_and_bounded_output(self):
        payload = {
            "done": True,
            "message": {"content": "Rollback restores the previous champion."},
            "prompt_eval_count": 73,
            "eval_count": 9,
        }
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(payload).encode()
        with (
            patch.dict(os.environ, OLLAMA_BASE_URL="http://ollama:11434", OLLAMA_MODEL="example"),
            patch("guardian.rag.urlopen", return_value=response) as call,
        ):
            result = rag.query("What restores the previous champion?", backend="ollama")
            req = call.call_args.args[0]
            self.assertEqual(req.full_url, "http://ollama:11434/api/chat")
            self.assertFalse(json.loads(req.data)["stream"])
            self.assertEqual(result["token_source"], "provider")
            self.assertEqual((result["input_tokens"], result["output_tokens"]), (73, 9))
            self.assertTrue(result["generation_called"])
            payload.pop("prompt_eval_count")
            response.__enter__.return_value.read.return_value = json.dumps(payload).encode()
            with self.assertRaises(rag.BackendError):
                rag.query("What restores the previous champion?", backend="ollama")

    def test_update_traces_omits_question_and_answer(self):
        fake_client = MagicMock()
        original = "Where is the rollback decision recorded?"
        with patch("guardian.rag_api._langfuse", return_value=fake_client):
            response = self.client.post("/v1/rag/query", json={"question": original})
        self.assertEqual(response.status_code, 200)
        calls = str(fake_client.mock_calls)
        self.assertNotIn(original, calls)
        self.assertNotIn(response.json()["answer"], calls)
        self.assertIn("prompt_sha256", calls)
        fake_client.start_observation.return_value.end.assert_called_once()

    def test_saved_local_evaluation_requires_matching_corpus(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "evaluation.json"
            data = rag.evaluate()
            for row in data["results"]:
                row.update(backend="ollama", model="test-fixture", token_source="provider")
            rag.save_evaluation(data, target)
            with patch.dict(os.environ, RAG_EVALUATIONS_FILE=str(target)):
                response = self.client.get("/v1/rag/evaluations")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.json()["results"]), 4)
                data["corpus_sha256"] = "stale"
                rag.save_evaluation(data, target)
                self.assertEqual(self.client.get("/v1/rag/evaluations").status_code, 503)
