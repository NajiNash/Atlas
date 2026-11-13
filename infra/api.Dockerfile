FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY apps/api/pyproject.toml apps/api/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock && useradd --create-home atlas
COPY --chown=atlas:atlas apps/api/ ./
RUN pip install --no-cache-dir --no-deps . && mkdir -p /data/sources && chown atlas:atlas /app /data/sources && chmod 700 /data/sources
USER atlas
EXPOSE 8000
CMD ["uvicorn", "atlas_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
