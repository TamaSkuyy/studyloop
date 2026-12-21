-- StudyLoop baseline schema (M0).
-- Append-only: never edit this file once applied; add a new 000N_*.sql instead.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE notebooks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sources (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    notebook_id uuid NOT NULL REFERENCES notebooks (id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('md', 'txt', 'pdf', 'url')),
    title text NOT NULL,
    origin text NOT NULL,
    sha256 text,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'ready', 'failed')),
    error text,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX sources_notebook_id_idx ON sources (notebook_id);

CREATE TABLE chunks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    notebook_id uuid NOT NULL REFERENCES notebooks (id) ON DELETE CASCADE,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    text text NOT NULL,
    heading text,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_id, ordinal)
);

CREATE INDEX chunks_notebook_id_idx ON chunks (notebook_id);
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);

CREATE TABLE chunk_embeddings (
    chunk_id uuid NOT NULL REFERENCES chunks (id) ON DELETE CASCADE,
    model text NOT NULL,
    dimensions integer NOT NULL CHECK (dimensions > 0),
    embedding vector NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chunk_id, model)
);

CREATE INDEX chunk_embeddings_model_idx ON chunk_embeddings (model);
