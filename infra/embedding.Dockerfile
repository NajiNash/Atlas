FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HOME=/model-cache \
    HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_XET=1 TOKENIZERS_PARALLELISM=false
WORKDIR /app
COPY infra/embedding-requirements.lock ./
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu \
      -r embedding-requirements.lock && useradd --create-home atlas \
      && mkdir /model-cache && chown atlas:atlas /model-cache
COPY apps/api/atlas_api/__init__.py apps/api/atlas_api/embedding_profile.py ./atlas_api/
COPY apps/api/atlas_api/rerank_profile.py ./atlas_api/
COPY apps/api/inference ./inference
USER atlas
CMD ["uvicorn", "inference.service:app", "--host", "0.0.0.0", "--port", "8001", "--limit-concurrency", "12", "--no-access-log"]
