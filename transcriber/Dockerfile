FROM python:3.12.16-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 HF_HOME=/models
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-deps --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
# Non-root user; it owns /models so that the named volume inherits the permissions.
RUN useradd --uid 1000 --create-home bigbro && mkdir /models && chown bigbro /models
COPY transcriber.py test_assign.py ./
USER bigbro
CMD ["python", "transcriber.py"]
