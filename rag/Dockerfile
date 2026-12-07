FROM python:3.12.16-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 HF_HOME=/models HF_HUB_DISABLE_TELEMETRY=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-deps --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
# Utilisateur non-root, même uid que le transcriber (ils partagent le volume /models).
RUN useradd --uid 1000 --create-home capte
COPY rag.py test_rag.py ./
COPY migrations ./migrations
USER capte
CMD ["python", "rag.py"]
