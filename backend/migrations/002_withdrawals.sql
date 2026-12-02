-- Withdrawal workflow: patrol cards may be retracted after they were found to
-- mislabel a rehearsal as a performance. A withdrawal creates a new immutable
-- revision of a batch; old profiles and runs keep their data but lose the
-- ability to drive handoffs until a refit revalidates against the original
-- approval.

ALTER TABLE datasets
    ADD COLUMN revision integer NOT NULL DEFAULT 0,
    ADD COLUMN withdrawn_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN original_rows jsonb,
    ADD COLUMN active_checksum char(64);

-- The ingested batch is immutable; rows keeps the currently active cards.
UPDATE datasets SET original_rows = rows, active_checksum = checksum WHERE original_rows IS NULL;
ALTER TABLE datasets ALTER COLUMN original_rows SET NOT NULL;

ALTER TABLE runs
    ADD COLUMN input_revision integer NOT NULL DEFAULT 0,
    ADD COLUMN superseded_at timestamptz;

CREATE TABLE withdrawals (
    id uuid PRIMARY KEY,
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    revision integer NOT NULL CHECK (revision >= 1),
    withdrawn_card_ids jsonb NOT NULL CHECK (jsonb_typeof(withdrawn_card_ids) = 'array'),
    added_card_ids jsonb NOT NULL CHECK (jsonb_typeof(added_card_ids) = 'array'),
    remaining_row_count integer NOT NULL,
    checksum char(64) NOT NULL,
    card_fingerprint char(64) NOT NULL,
    request_key text,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (dataset_id, revision),
    UNIQUE (created_by, request_key),
    UNIQUE (dataset_id, card_fingerprint)
);

CREATE INDEX withdrawals_dataset ON withdrawals (dataset_id, revision DESC);

-- Every handoff (release manifest, CSV delivery or capacity allocation) is
-- journaled together with the exact batch revision and the approval basis the
-- downstream consumer is allowed to rely on.
CREATE TABLE handoff_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    event_type text NOT NULL CHECK (event_type IN ('release_manifest','release_csv','observation_rounds')),
    input_revision integer NOT NULL,
    active_checksum char(64) NOT NULL,
    dataset_sha256 char(64) NOT NULL,
    capacity integer CHECK (capacity IS NULL OR capacity BETWEEN 0 AND 500),
    item_count integer NOT NULL,
    basis_type text NOT NULL CHECK (basis_type IN ('reviewer_approval','carried_approval')),
    basis_run_id uuid REFERENCES runs(id),
    basis_revision integer,
    basis_reviewer text,
    actor_id uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX handoff_events_run ON handoff_events (run_id, id DESC);
CREATE INDEX handoff_events_dataset ON handoff_events (dataset_id, id DESC);
