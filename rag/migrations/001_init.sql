-- Index dérivé de data/transcripts : tout est reconstructible (voir rag.py).
-- Les horodatages sont des timestamptz ; les sessions tournent en Europe/Paris.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE files (
    name          text PRIMARY KEY,            -- ex. 2026-12-07_21-20-44.json
    mtime         double precision NOT NULL,   -- mtime du JSON au moment de l'indexation
    started_at    timestamptz NOT NULL,
    audio_seconds real,
    indexed_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE segments (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file     text NOT NULL REFERENCES files(name) ON DELETE CASCADE,
    start_at timestamptz NOT NULL,
    end_at   timestamptz NOT NULL,
    speaker  text,                             -- NULL = locuteur inconnu
    text     text NOT NULL
);
CREATE INDEX segments_start_at ON segments (start_at);

-- Fenêtres d'environ une minute : l'unité de la recherche hybride.
CREATE TABLE passages (
    id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file      text NOT NULL REFERENCES files(name) ON DELETE CASCADE,
    start_at  timestamptz NOT NULL,
    end_at    timestamptz NOT NULL,
    speakers  text[] NOT NULL,
    text      text NOT NULL,
    tsv       tsvector GENERATED ALWAYS AS (to_tsvector('french', text)) STORED,
    embedding vector(1024) NOT NULL            -- BAAI/bge-m3, normalisé
);
CREATE INDEX passages_start_at ON passages (start_at);
CREATE INDEX passages_tsv ON passages USING gin (tsv);
CREATE INDEX passages_embedding ON passages USING hnsw (embedding vector_cosine_ops);
