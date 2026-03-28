# RAG workload

The workload answers questions about the ModelGuardian operations corpus. Seven short passages, two prompt templates and eleven labeled questions live in [guardian/rag_data](../guardian/rag_data). BM25 returns up to two passages. The default extractive generator selects a sentence locally, so the entire comparison runs on a laptop without weights, API keys or model-token charges. The Ollama backend runs real model inference using the same retrieval step and versioned prompts.

## Try a query

```bash
curl -s http://localhost:8000/v1/rag/query \
  -H 'Content-Type: application/json' \
  -d '{"question":"Where is the rollback decision recorded?","prompt_version":"v2"}'
curl -s http://localhost:8000/v1/rag/evaluations
python -m guardian.rag --backend extractive
```

Each answer includes its backend, model, prompt version and SHA-256, ordered evidence IDs, end-to-end latency, input/output token counts and lexical evidence coverage. The API adds an active OpenTelemetry trace identifier when tracing is configured. The first prompt asks for an answer using the first passage. The second asks for a supported sentence and a source citation. The extractive generator implements these instructions explicitly. No-term-overlap queries return an abstention before generation.

## Run a local LLM

For Compose, set `OLLAMA_BASE_URL=http://ollama:11434` and `OLLAMA_MODEL=qwen2.5:0.5b` in the generated `.env`. Starting the optional profile and pulling the weights requires a download and additional disk and memory. Choose a model that fits your host.

```bash
docker compose --profile ollama up -d ollama api
docker compose exec ollama ollama pull qwen2.5:0.5b
```

For a separately managed Ollama instance, set `OLLAMA_BASE_URL` to its reachable address. A host process can use `http://127.0.0.1:11434`. Keep the server on a trusted network. The backend uses nonstreaming chat, temperature zero, seed 17 and a 160-output-token limit. Two simultaneous generation requests per API process are permitted. Model selection and the destination URL come from operator configuration.

```bash
curl -s http://localhost:8000/v1/rag/query \
  -H 'Content-Type: application/json' \
  -d '{"backend":"ollama","question":"Which tool records experiment metrics?"}'
python -m guardian.rag --backend ollama --output ollama-evaluation.json
```

Run the CLI in an environment with the same Ollama settings. To compare model versions, pin and record the Ollama model digest with each exported report and run the same command for each version. The report includes the requested model tag, dataset and corpus digests, template hashes, case counts and measured values. A movable model tag alone is insufficient to reproduce an old run.

The HTTP evaluation endpoint computes and caches the two extractive configurations per process. With Compose, run `docker compose exec api python -m guardian.rag --backend ollama --output /var/lib/modelguardian/ollama-evaluation.json`. It writes the measured comparison into the model-data volume. Set `RAG_EVALUATIONS_FILE=/var/lib/modelguardian/ollama-evaluation.json` in `.env` and recreate the API with `docker compose up -d --no-deps api`. The dashboard then displays the Ollama rows alongside the extractive rows. Outside Compose, mount a completed report and set the same variable to its path. An incompatible artifact produces a 503. Refreshing the dashboard never calls the local generation backend.

## Metrics and interpretation

| Measurement | Population and definition |
| --- | --- |
| Recall@2 | Fraction of the labeled relevant passages retrieved, averaged over ten answerable cases. |
| Mean reciprocal rank | Reciprocal rank of the first relevant passage for each answerable case, with zero for misses. |
| Groundedness proxy | Fraction of distinct answer content words appearing in retrieved passages. Excludes citation brackets and abstentions. |
| Task success | Fraction of all eleven cases containing the required reference phrases, or exactly abstaining on the unsupported question. |
| Latency | Mean wall-clock retrieval-plus-answer time across the benchmark. API Prometheus histograms measure query handler time. |
| Token usage | Sums of Ollama's prompt and generation counts. Extractive responses use zero model tokens. |

Lexical coverage can score a contradiction highly if it reuses source words. Exact phrase checks can undercount paraphrases. A broader labeled holdout and human factuality review are needed before using these scores to make a release decision. Temperature, seed and a fixed corpus reduce repeatability noise, while model build, host load and hardware still affect results.

## Tracing and boundaries

For metadata-only Langfuse observations, install the integration dependencies and configure all three variables `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` with a reachable project. A separate SDK tracer provider limits Langfuse export to these observations. The handler supplies the model, prompt hash, document IDs, coverage and provider usage. Input text, retrieved text and generated answers are omitted from observation fields. Raw questions and passages do reach the explicitly configured Ollama server. Queries have no tools, shell, write access or deployment permissions. Compose exposes the query route on loopback. Inside a Kubernetes cluster any caller able to reach the API Service can submit a query. Enabling Ollama grants those callers access to generation capacity. The two-request concurrency limit bounds in-flight work per process. A gateway must enforce per-principal quotas, authentication and rate limits for a shared deployment. Keep the Kubernetes Service private until those controls are in place.

Prometheus exposes the `modelguardian_rag_requests_total`, `modelguardian_rag_latency_seconds`, `modelguardian_rag_tokens_total` and `modelguardian_rag_groundedness` families. Only bounded configuration, direction and outcome labels are used. A baseline-only deployment can leave the Ollama and Langfuse settings empty.

[Ollama chat API](https://docs.ollama.com/api/chat) · [Langfuse observation types](https://langfuse.com/docs/observability/features/observation-types) · [Langfuse SDK v3](https://pypi.org/project/langfuse/3.10.2/)
