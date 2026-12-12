CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

CREATE TABLE IF NOT EXISTS incidents (
    id uuid PRIMARY KEY, symptom text NOT NULL, started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'new' CHECK (status IN ('new','running','review','complete','failed')),
    snapshot jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS node_events (
    seq bigserial PRIMARY KEY, incident_id uuid NOT NULL REFERENCES incidents ON DELETE CASCADE,
    at timestamptz NOT NULL DEFAULT clock_timestamp(), node text NOT NULL, detail text NOT NULL
);
CREATE INDEX IF NOT EXISTS journal ON node_events(incident_id,seq);
CREATE TABLE IF NOT EXISTS deployments (
    id bigserial PRIMARY KEY, incident_id uuid NOT NULL REFERENCES incidents ON DELETE CASCADE,
    at timestamptz NOT NULL DEFAULT clock_timestamp(), image text NOT NULL, changes jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS releases ON deployments(incident_id,at DESC);
CREATE TABLE IF NOT EXISTS app_logs (
    id bigserial PRIMARY KEY, incident_id uuid NOT NULL REFERENCES incidents ON DELETE CASCADE,
    at timestamptz NOT NULL DEFAULT clock_timestamp(), severity text NOT NULL,
    trace_id uuid NOT NULL, message text NOT NULL
);
CREATE INDEX IF NOT EXISTS log_window ON app_logs(incident_id,at DESC);
CREATE INDEX IF NOT EXISTS log_trace ON app_logs(trace_id);
CREATE TABLE IF NOT EXISTS orders (id integer PRIMARY KEY, touches bigint NOT NULL DEFAULT 0);
INSERT INTO orders(id) VALUES (1) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS runbooks (
    section text PRIMARY KEY, body text NOT NULL, embedding vector(384) NOT NULL,
    terms tsvector GENERATED ALWAYS AS (to_tsvector('english',section || ' ' || body)) STORED
);
CREATE INDEX IF NOT EXISTS runbook_fts ON runbooks USING gin(terms);
GRANT USAGE ON SCHEMA public TO checkout;
GRANT SELECT, UPDATE ON orders TO checkout;
GRANT SELECT ON deployments TO checkout;
GRANT INSERT ON app_logs TO checkout;
GRANT USAGE ON SEQUENCE app_logs_id_seq TO checkout;
