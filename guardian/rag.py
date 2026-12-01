"""Small local RAG workload and repeatable, labeled retrieval/generation benchmark."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import tempfile
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

DATA = Path(__file__).with_name("rag_data")
ABSTENTION = "Insufficient evidence."
STOPWORDS = set(
    "a an the to and or in on for after do does is are can how i it what when which should of".split()
)


class BackendError(RuntimeError):
    """A configured generation backend could not produce a valid answer."""


@lru_cache(maxsize=3)
def _asset(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def _digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def _words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def _terms(text):
    return [word for word in _words(text) if word not in STOPWORDS]


def retrieve(question, k=2):
    """Rank a closed, versioned runbook corpus with BM25; omit zero-overlap hits."""
    documents = _asset("corpus.json")["documents"]
    counts = [Counter(_terms(doc["text"])) for doc in documents]
    average_length = sum(sum(freq.values()) for freq in counts) / len(counts)
    query = set(_terms(question))
    document_frequency = {term: sum(term in freq for freq in counts) for term in sorted(query)}
    ranked = []
    for doc, freq in zip(documents, counts):
        score = 0.0
        length_ratio = sum(freq.values()) / average_length
        for term, frequency in document_frequency.items():
            idf = math.log1p((len(counts) - frequency + 0.5) / (frequency + 0.5))
            tf = freq[term]
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length_ratio))
        if score > 0:
            ranked.append((score, doc))
    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
    return [doc for _, doc in ranked[:k]]


def _extract(question, documents, prompt_version):
    if prompt_version == "v1":
        return documents[0]["text"].split(". ")[0].rstrip(".") + "."
    query = set(_terms(question))
    sentences = [
        (s.strip(), doc["id"]) for doc in documents for s in re.split(r"(?<=\.)\s+", doc["text"]) if s.strip()
    ]
    answer, source = max(sentences, key=lambda pair: len(query & set(_terms(pair[0]))))
    return f"{answer} [{source}]"


def _ollama(messages, model):
    base = os.getenv("OLLAMA_BASE_URL", "")
    if not base or not model:
        raise BackendError("Set OLLAMA_BASE_URL and OLLAMA_MODEL to enable local generation.")
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0, "seed": 17, "num_predict": 160, "num_ctx": 2048},
    }
    headers = {"Content-Type": "application/json"}
    try:
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    except ImportError:
        pass
    else:
        TraceContextTextMapPropagator().inject(headers)
    request = Request(
        base.rstrip("/") + "/api/chat", data=json.dumps(body).encode(), headers=headers, method="POST"
    )
    try:
        with urlopen(request, timeout=45) as response:
            payload = json.loads(response.read(262145))
        answer = payload["message"]["content"]
        if payload.get("done") is not True or not isinstance(answer, str) or not answer.strip():
            raise ValueError("Incomplete generation")
        usage = [payload[key] for key in ("prompt_eval_count", "eval_count")]
        if any(type(count) is not int or count < 0 for count in usage):
            raise ValueError("Invalid token counts")
        return answer.strip(), *usage
    except (URLError, OSError, ValueError, KeyError, TypeError) as error:
        raise BackendError("Local model unavailable or returned an incomplete response.") from error


def _groundedness(answer, documents):
    """Unigram coverage proxy for answered queries, excluding bracketed source IDs."""
    if answer.strip().casefold() == ABSTENTION.casefold():
        return None
    claims = set(_terms(re.sub(r"\[[^\]]*\]", "", answer)))
    context = set(_terms(" ".join(doc["text"] for doc in documents)))
    return len(claims & context) / len(claims) if claims else 0.0


def query(question, prompt_version="v2", backend="extractive"):
    if prompt_version not in _asset("prompts.json") or backend not in {"extractive", "ollama"}:
        raise ValueError("Unknown prompt or backend")
    if not isinstance(question, str) or not question.strip() or len(question) > 1200:
        raise ValueError("Supply a question of 1–1200 characters")
    started = time.perf_counter()
    documents = retrieve(question)
    template = _asset("prompts.json")[prompt_version]
    model = "sentence-selector-v1" if backend == "extractive" else os.getenv("OLLAMA_MODEL", "")
    source = "no_model_tokens" if backend == "extractive" else "provider"
    generation_called = False
    if backend == "ollama" and (not os.getenv("OLLAMA_BASE_URL") or not model):
        raise BackendError("Set OLLAMA_BASE_URL and OLLAMA_MODEL to enable local generation.")
    if not documents:
        answer, input_tokens, output_tokens = ABSTENTION, 0, 0
    elif backend == "extractive":
        answer, input_tokens, output_tokens = _extract(question, documents, prompt_version), 0, 0
    else:
        messages = [
            {"role": "system", "content": template},
            {"role": "user", "content": json.dumps({"question": question, "passages": documents})},
        ]
        answer, input_tokens, output_tokens = _ollama(messages, model)
        generation_called = True
    return {
        "answer": answer,
        "retrieved": [doc["id"] for doc in documents],
        "corpus": _asset("corpus.json")["id"],
        "model": model,
        "backend": backend,
        "prompt_version": prompt_version,
        "prompt_sha256": _digest(template),
        "latency_ms": (time.perf_counter() - started) * 1000,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "token_source": source,
        "generation_called": generation_called,
        "groundedness": _groundedness(answer, documents),
    }


def evaluate(backend="extractive"):
    """Score both prompt configurations on the same corpus and reference questions."""
    gold = _asset("gold.json")
    summaries = []
    for version in _asset("prompts.json"):
        recall, reciprocal_rank, coverage, success = [], [], [], []
        measurements = []
        for case in gold["cases"]:
            result = query(case["question"], version, backend)
            measurements.append(result)
            relevant = set(case["relevant"])
            if relevant:
                found = [i for i, doc in enumerate(result["retrieved"], 1) if doc in relevant]
                recall.append(len(found) / len(relevant))
                reciprocal_rank.append(1 / found[0] if found else 0)
                words = " " + " ".join(_words(result["answer"])) + " "
                success.append(all(f" {phrase} " in words for phrase in case["required_phrases"]))
            else:
                success.append(result["answer"].casefold() == ABSTENTION.casefold())
            if result["groundedness"] is not None:
                coverage.append(result["groundedness"])
        last = measurements[-1]
        n = len(measurements)
        summaries.append(
            {
                "backend": backend,
                "model": last["model"],
                "prompt_version": version,
                "prompt_sha256": last["prompt_sha256"],
                "recall_at_k": sum(recall) / len(recall),
                "mrr": sum(reciprocal_rank) / len(reciprocal_rank),
                "groundedness": sum(coverage) / len(coverage) if coverage else None,
                "answered_cases": len(coverage),
                "retrieval_k": 2,
                "cases": n,
                "task_success": sum(success) / n,
                "token_source": last["token_source"],
                "mean_latency_ms": sum(item["latency_ms"] for item in measurements) / n,
                "input_tokens": sum(item["input_tokens"] for item in measurements),
                "output_tokens": sum(item["output_tokens"] for item in measurements),
            }
        )
    return {
        "dataset": gold["id"],
        "dataset_sha256": _digest(gold),
        "corpus_sha256": _digest(_asset("corpus.json")),
        "results": summaries,
    }


def save_evaluation(report, target):
    """Atomically replace a previous completed evaluation after all cases succeeded."""
    target = Path(target)
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as out:
        scratch = Path(out.name)
        try:
            json.dump(report, out, indent=2, allow_nan=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            scratch.unlink(missing_ok=True)
            raise
    try:
        scratch.replace(target)
    finally:
        scratch.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("extractive", "ollama"), default="extractive")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = evaluate(args.backend)
    if args.output:
        save_evaluation(report, args.output)
    else:
        print(json.dumps(report, indent=2, allow_nan=False))
