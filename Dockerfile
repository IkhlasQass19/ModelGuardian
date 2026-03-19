FROM python:3.11-slim-bookworm
ARG GIT_COMMIT
LABEL org.opencontainers.image.revision=${GIT_COMMIT}
ENV GIT_COMMIT=${GIT_COMMIT}
ENV MLFLOW_DISABLE_TELEMETRY=true PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 HOME=/home/guardian

RUN groupadd --gid 10001 guardian && useradd --uid 10001 --gid guardian --create-home guardian \
 && install -d -o guardian -g guardian /app /var/lib/modelguardian /var/lib/mlflow/artifacts \
 && apt-get update && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements-integrations.txt constraints-linux.txt ./
RUN pip install --no-cache-dir -c constraints-linux.txt -r requirements.txt -r requirements-integrations.txt && pip check
COPY guardian ./guardian
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "guardian.api:app", "--host", "0.0.0.0", "--port", "8000"]
