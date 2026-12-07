ALTER TABLE bench_histories ADD COLUMN instrument_code text;
ALTER TABLE bench_histories ADD COLUMN kit_code text;

CREATE TABLE blind_scores(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    bridge_type text NOT NULL CHECK(bridge_type IN('fixed','floating')),
    fit_codes jsonb NOT NULL,
    blind_codes jsonb NOT NULL,
    blind_count int NOT NULL CHECK(blind_count>0),
    fit_count int NOT NULL CHECK(fit_count>=20),
    distinct_kit_count int NOT NULL CHECK(distinct_kit_count>0),
    tension_mae real,
    action_mae real,
    status text NOT NULL DEFAULT 'active' CHECK(status IN('active','withdrawn')),
    created_at timestamptz NOT NULL DEFAULT now(),
    withdrawn_at timestamptz,
    CHECK((status='withdrawn')=(withdrawn_at IS NOT NULL)),
    CHECK(status='withdrawn' OR(tension_mae IS NOT NULL AND action_mae IS NOT NULL))
);
CREATE INDEX blind_scores_bridge_idx ON blind_scores(bridge_type,id DESC);

CREATE TABLE bench_corrections(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    original_code text NOT NULL REFERENCES bench_histories(code),
    revised_code text NOT NULL UNIQUE REFERENCES bench_histories(code),
    bridge_type text NOT NULL CHECK(bridge_type IN('fixed','floating')),
    by_admin text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK(original_code<>revised_code)
);
CREATE INDEX bench_corrections_bridge_idx ON bench_corrections(bridge_type);
