FROM python:3.12.16-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_RETRIES=15 PIP_DEFAULT_TIMEOUT=60 HF_HOME=/models HOME=/tmp USER=bigbro
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-deps --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
# Never root. The uid is the one of the user of the machine (compose.yml), not always 1000: the named
# volume /models inherits these open permissions.
RUN useradd --uid 1000 --create-home bigbro && mkdir -m 1777 /models
COPY transcriber.py test_assign.py ./
USER bigbro
CMD ["python", "transcriber.py"]
