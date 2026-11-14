FROM python:3.13-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY apps/api/pyproject.toml apps/api/requirements.lock ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade zlib1g \
    && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' zlib1g)" ge '1:1.3.dfsg+really1.3.1-1+deb13u1' \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.lock \
    && useradd --create-home atlas
COPY --chown=atlas:atlas apps/api/ ./
RUN pip install --no-cache-dir --no-deps . \
    && python -m pip check \
    && python -m pip uninstall -y pip \
    && mkdir -p /data/sources && chown atlas:atlas /app /data/sources && chmod 700 /data/sources
USER atlas
EXPOSE 8000
CMD ["uvicorn", "atlas_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
