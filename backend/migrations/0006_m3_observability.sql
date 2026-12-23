-- M3 observability: per-request events, provider call ledger, error reporting.
-- Append-only migration: never edit an applied file.

CREATE TABLE request_events (
    id bigserial PRIMARY KEY,
    request_id text NOT NULL,
    method text NOT NULL,
    path text NOT NULL,
    route text NOT NULL,
    status integer NOT NULL CHECK (status >= 100 AND status <= 599),
    latency_ms integer NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    error_code text,
    error_message text,
    client_ip text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX request_events_created_at_idx ON request_events (created_at DESC);

CREATE TABLE provider_calls (
    id bigserial PRIMARY KEY,
    request_id text,
    endpoint text NOT NULL,
    notebook_id uuid REFERENCES notebooks (id) ON DELETE SET NULL,
    provider text NOT NULL,
    method text NOT NULL CHECK (method IN ('chat', 'embed', 'complete')),
    model text NOT NULL,
    input_tokens integer NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens integer NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    total_tokens integer NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
    cost_usd numeric(12, 6),
    latency_ms integer NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    status text NOT NULL CHECK (status IN ('ok', 'error')),
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX provider_calls_created_at_idx ON provider_calls (created_at DESC);
CREATE INDEX provider_calls_notebook_id_idx ON provider_calls (notebook_id);
