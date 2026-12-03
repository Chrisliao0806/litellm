# syntax=docker/dockerfile:1
#
# The TARS LiteLLM gateway: the official LiteLLM image plus TARS's hooks (the reasoning
# policy every model is held to), the proxy config and the TARS-LLM name and logo on the
# Admin UI, so the image alone is the deployment.
# Build from the repository root (README「建置映像」):
#
#   docker build -f deploy/tars/Dockerfile \
#     --build-arg TARS_LITELLM_VERSION=1.110.4-tars.1 \
#     -t harbor.tarsai.tw:18080/<客戶>/tars-litellm:1.110.4-tars.1 deploy/tars
#
# The base is the official image, not this repository's source: upgrading LiteLLM means
# changing LITELLM_BASE_IMAGE (a digest-pinned official image).
ARG LITELLM_BASE_IMAGE=ghcr.io/berriai/litellm-database:v1.110.4@sha256:d8cd8c5b8bde7e3959b22f5adbd5492d5a12be143173ebb1c7a4f30d07028005
FROM ${LITELLM_BASE_IMAGE}

ARG TARS_LITELLM_VERSION=dev
LABEL org.opencontainers.image.title="tars-litellm" \
      org.opencontainers.image.version="${TARS_LITELLM_VERSION}"

ENV PYTHONPATH=/app/tars \
    STORE_MODEL_IN_DB=True \
    UI_LOGO_PATH=/app/tars/assets/logo.png \
    LITELLM_FAVICON_URL=/app/tars/assets/favicon.ico

COPY config.yaml check.py rebrand.py hooks/*.py /app/tars/
COPY assets/ /app/tars/assets/

RUN python /app/tars/check.py && python /app/tars/rebrand.py

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4000/health/liveliness', timeout=5)"]

CMD ["--config", "/app/tars/config.yaml", "--port", "4000"]
