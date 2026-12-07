FROM python:3.12.16-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 HF_HOME=/models
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-deps --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
# Utilisateur non-root ; /models lui appartient pour que le volume nommé hérite des droits.
RUN useradd --uid 1000 --create-home capte && mkdir /models && chown capte /models
COPY transcriber.py test_assign.py ./
USER capte
CMD ["python", "transcriber.py"]
