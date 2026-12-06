-- OB1 (Open Brain) on the shared Postgres, database `ob1`, schema `ob1`.
--
-- Port of NateBJones-Projects/OB1 @ 238df6c (docs/01-getting-started.md):
-- the `thoughts` table, its indexes, the updated_at trigger and
-- match_thoughts(). Differences: 768-dim embeddings (Ollama nomic-embed-text
-- instead of OpenRouter text-embedding-3-small), explicit `kind`/`subject`
-- columns next to `metadata`, no Supabase RLS (a single Postgres role, `ob1`,
-- and only the OB1 service connects). New: sources, proposals, outcomes, runs.
--
-- Idempotent: applied by ob1-migrate.service on every activation, as role ob1.
-- The extension and schema are created beforehand by the superuser.

SET search_path = ob1, public;

CREATE TABLE IF NOT EXISTS thoughts (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  content             text NOT NULL,
  embedding           vector(768),
  -- observation | task | idea | reference | person_note (upstream types),
  -- plus capture | email | calendar | review from the agent's own flows.
  kind                text NOT NULL DEFAULT 'observation',
  subject             text,
  metadata            jsonb NOT NULL DEFAULT '{}'::jsonb,
  content_fingerprint text,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS thoughts_fingerprint
  ON thoughts (content_fingerprint) WHERE content_fingerprint IS NOT NULL;
CREATE INDEX IF NOT EXISTS thoughts_embedding ON thoughts USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS thoughts_metadata ON thoughts USING gin (metadata);
CREATE INDEX IF NOT EXISTS thoughts_created ON thoughts (created_at DESC);
CREATE INDEX IF NOT EXISTS thoughts_kind ON thoughts (kind);

CREATE OR REPLACE FUNCTION update_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS thoughts_updated_at ON thoughts;
CREATE TRIGGER thoughts_updated_at BEFORE UPDATE ON thoughts
  FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- Upstream signature, 768 dims. nomic-embed-text similarities run lower than
-- OpenAI's, hence the lower default threshold (upstream: 0.7).
CREATE OR REPLACE FUNCTION match_thoughts(
  query_embedding vector(768),
  match_threshold float DEFAULT 0.35,
  match_count int DEFAULT 10,
  filter jsonb DEFAULT '{}'::jsonb
)
RETURNS TABLE (id uuid, content text, kind text, subject text, metadata jsonb,
               similarity float, created_at timestamptz)
LANGUAGE sql STABLE AS $$
  SELECT t.id, t.content, t.kind, t.subject, t.metadata,
         1 - (t.embedding <=> query_embedding) AS similarity, t.created_at
  FROM ob1.thoughts t
  WHERE t.embedding IS NOT NULL
    AND 1 - (t.embedding <=> query_embedding) > match_threshold
    AND (filter = '{}'::jsonb OR t.metadata @> filter)
  ORDER BY t.embedding <=> query_embedding
  LIMIT match_count;
$$;

-- One row per canonical URL ever captured: duplicate detection.
CREATE TABLE IF NOT EXISTS sources (
  canonical_url text PRIMARY KEY,
  first_seen    timestamptz NOT NULL DEFAULT now(),
  last_seen     timestamptz NOT NULL DEFAULT now(),
  capture_count integer NOT NULL DEFAULT 1,
  note_id       uuid,
  note_path     text,
  title         text
);

-- Tasks the agent proposed in the agent-inbox calendar. Needed to notice
-- proposals that were deleted rather than completed.
CREATE TABLE IF NOT EXISTS proposals (
  uid        text PRIMARY KEY,
  note_id    uuid,
  note_path  text,
  title      text NOT NULL,
  task_url   text,
  created_at timestamptz NOT NULL DEFAULT now(),
  state      text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'completed', 'deleted')),
  closed_at  timestamptz
);
CREATE INDEX IF NOT EXISTS proposals_open ON proposals (state) WHERE state = 'open';

-- What became of each proposal (accepted = completed, not accepted = deleted).
CREATE TABLE IF NOT EXISTS outcomes (
  id          bigserial PRIMARY KEY,
  proposal_id text NOT NULL REFERENCES proposals (uid),
  kind        text NOT NULL DEFAULT 'task',
  accepted    boolean NOT NULL,
  at          timestamptz NOT NULL DEFAULT now()
);

-- One row per pipeline stage of a capture (extract, classify, write, ...).
CREATE TABLE IF NOT EXISTS runs (
  id          bigserial PRIMARY KEY,
  capture_id  text NOT NULL,
  stage       text NOT NULL,
  status      text NOT NULL CHECK (status IN ('ok', 'error', 'skipped')),
  model       text,
  error       text,
  duration_ms integer,
  at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS runs_capture ON runs (capture_id);
