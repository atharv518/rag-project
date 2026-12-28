FROM python:3.12-slim-bookworm
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY scripts/prepare_embeddings.py scripts/
RUN python scripts/prepare_embeddings.py
COPY app app
COPY alembic alembic
COPY alembic.ini .
RUN mkdir /srv/.documents && chown 10001 /srv/.documents
USER 10001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
