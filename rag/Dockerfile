FROM python:3.12.16-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_RETRIES=15 PIP_DEFAULT_TIMEOUT=60 HF_HOME=/models HF_HUB_DISABLE_TELEMETRY=1 HOME=/tmp USER=bigbro
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-deps --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
# Non-root user, same uid as the transcriber (they share the /models volume).
RUN useradd --uid 1000 --create-home bigbro && mkdir -m 1777 /models
COPY rag.py app_api.py voices.py test_rag.py ./
COPY migrations ./migrations
USER bigbro
CMD ["python", "rag.py"]
