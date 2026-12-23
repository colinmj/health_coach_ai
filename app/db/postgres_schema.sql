-- =============================================================================
-- Health Coach AI — PostgreSQL Schema
-- =============================================================================
-- Idempotent: safe to run multiple times (CREATE TABLE IF NOT EXISTS,
-- CREATE OR REPLACE VIEW, CREATE INDEX IF NOT EXISTS).
-- =============================================================================


-- -----------------------------------------------------------------------------
-- Revert: move all tables back to public and drop named schemas (idempotent)
-- -----------------------------------------------------------------------------

DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'hevy_workouts'     AND schemaname = 'workout') THEN ALTER TABLE workout.hevy_workouts     SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'hevy_exercises'    AND schemaname = 'workout') THEN ALTER TABLE workout.hevy_exercises    SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'hevy_sets'         AND schemaname = 'workout') THEN ALTER TABLE workout.hevy_sets         SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'strong_workouts'   AND schemaname = 'workout') THEN ALTER TABLE workout.strong_workouts   SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'strong_exercises'  AND schemaname = 'workout') THEN ALTER TABLE workout.strong_exercises  SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'strong_sets'       AND schemaname = 'workout') THEN ALTER TABLE workout.strong_sets       SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'manual_workouts'   AND schemaname = 'workout') THEN ALTER TABLE workout.manual_workouts   SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'manual_exercises'  AND schemaname = 'workout') THEN ALTER TABLE workout.manual_exercises  SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'manual_sets'       AND schemaname = 'workout') THEN ALTER TABLE workout.manual_sets       SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'exercises'         AND schemaname = 'workout') THEN ALTER TABLE workout.exercises         SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'training_programs' AND schemaname = 'workout') THEN ALTER TABLE workout.training_programs SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'training_blocks'   AND schemaname = 'workout') THEN ALTER TABLE workout.training_blocks   SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'form_analyses'     AND schemaname = 'workout') THEN ALTER TABLE workout.form_analyses     SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'recovery'          AND schemaname = 'health')  THEN ALTER TABLE health.recovery           SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'sleep'             AND schemaname = 'health')  THEN ALTER TABLE health.sleep              SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'activities'        AND schemaname = 'health')  THEN ALTER TABLE health.activities         SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'body_measurements' AND schemaname = 'health')  THEN ALTER TABLE health.body_measurements  SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'nutrition_daily'   AND schemaname = 'health')  THEN ALTER TABLE health.nutrition_daily    SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'nutrition_foods'   AND schemaname = 'health')  THEN ALTER TABLE health.nutrition_foods    SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'biomarkers'        AND schemaname = 'health')  THEN ALTER TABLE health.biomarkers         SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'sessions'          AND schemaname = 'agent')   THEN ALTER TABLE agent.sessions            SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'messages'          AND schemaname = 'agent')   THEN ALTER TABLE agent.messages            SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'insights'          AND schemaname = 'agent')   THEN ALTER TABLE agent.insights            SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'goals'             AND schemaname = 'agent')   THEN ALTER TABLE agent.goals               SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'protocols'         AND schemaname = 'agent')   THEN ALTER TABLE agent.protocols           SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'actions'           AND schemaname = 'agent')   THEN ALTER TABLE agent.actions             SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'action_compliance' AND schemaname = 'agent')   THEN ALTER TABLE agent.action_compliance   SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'token_usage'       AND schemaname = 'platform') THEN ALTER TABLE platform.token_usage     SET SCHEMA public; END IF;
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'tool_usage'        AND schemaname = 'platform') THEN ALTER TABLE platform.tool_usage      SET SCHEMA public; END IF;
    DROP SCHEMA IF EXISTS workout  CASCADE;
    DROP SCHEMA IF EXISTS health   CASCADE;
    DROP SCHEMA IF EXISTS agent    CASCADE;
    DROP SCHEMA IF EXISTS platform CASCADE;
END $$;


-- -----------------------------------------------------------------------------
-- Users & auth
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS users (
    id            SERIAL      PRIMARY KEY,
    email         TEXT        UNIQUE NOT NULL,
    name          TEXT,
    date_of_birth DATE,
    sex           TEXT        CHECK (sex IN ('male', 'female', 'other')),
    height_cm     REAL,
    weight_kg     REAL,        -- latest value, updated by body composition sync
    fat_ratio     REAL,        -- latest value, updated by body composition sync
    units         TEXT        NOT NULL DEFAULT 'metric' CHECK (units IN ('metric', 'imperial')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Migrate: add auth + profile columns if upgrading from older schema
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS date_of_birth DATE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS sex           TEXT CHECK (sex IN ('male', 'female', 'other'));
ALTER TABLE users ADD COLUMN IF NOT EXISTS height_cm     REAL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS weight_kg     REAL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS fat_ratio     REAL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS units         TEXT NOT NULL DEFAULT 'metric' CHECK (units IN ('metric', 'imperial'));

-- Migrate: add tier + Stripe subscription columns
ALTER TABLE users ADD COLUMN IF NOT EXISTS tier                   TEXT NOT NULL DEFAULT 'free';
ALTER TABLE users ADD COLUMN IF NOT EXISTS stripe_customer_id     TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS stripe_subscription_id TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_status    TEXT DEFAULT 'none';
ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_ends_at   TIMESTAMPTZ;

-- Migrate: add training IQ
ALTER TABLE users ADD COLUMN IF NOT EXISTS training_iq TEXT
    CHECK (training_iq IN ('beginner', 'novice', 'intermediate', 'advanced', 'elite'));

-- Migrate: add health profile fields
ALTER TABLE users ADD COLUMN IF NOT EXISTS injuries          TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS health_conditions TEXT;

-- Migrate: workout source preference
ALTER TABLE users ADD COLUMN IF NOT EXISTS workout_source TEXT
    CHECK (workout_source IN ('hevy', 'manual', 'strong'));

-- Migrate: Clerk auth
ALTER TABLE users ADD COLUMN IF NOT EXISTS clerk_user_id TEXT UNIQUE;

CREATE INDEX IF NOT EXISTS idx_users_stripe_customer ON users(stripe_customer_id);

-- One row per (user, source). Stores OAuth tokens and tracks sync state.
CREATE TABLE IF NOT EXISTS user_integrations (
    id               SERIAL      PRIMARY KEY,
    user_id          INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source           TEXT        NOT NULL,  -- 'hevy' | 'whoop' | 'withings' | 'cronometer' | etc.
    auth_type        TEXT        NOT NULL DEFAULT 'api_key' CHECK (auth_type IN ('oauth', 'api_key', 'upload')),
    is_active        BOOLEAN     NOT NULL DEFAULT TRUE,
    access_token     TEXT,
    refresh_token    TEXT,
    token_expires_at TIMESTAMPTZ,
    last_synced_at   TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, source)
);

-- Migrate: external user ID for webhook mapping
ALTER TABLE user_integrations ADD COLUMN IF NOT EXISTS external_user_id TEXT;
ALTER TABLE user_integrations ADD COLUMN IF NOT EXISTS needs_reauth BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_user_integrations_source_ext_user
    ON user_integrations (source, external_user_id);

CREATE TABLE IF NOT EXISTS processed_webhooks (
    workout_id    TEXT        NOT NULL,
    event_type    TEXT        NOT NULL,
    processed_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (workout_id, event_type)
);

CREATE TABLE IF NOT EXISTS user_data_imports (
    id         SERIAL      PRIMARY KEY,
    user_id    INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    data_type  TEXT        NOT NULL,
    source     TEXT        NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, data_type)
);


-- -----------------------------------------------------------------------------
-- Strength — Hevy
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS hevy_workouts (
    id         SERIAL      PRIMARY KEY,
    user_id    INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    hevy_id    TEXT        NOT NULL,
    title      TEXT,
    start_time TIMESTAMPTZ,
    end_time   TIMESTAMPTZ,
    synced_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, hevy_id)
);

CREATE TABLE IF NOT EXISTS hevy_exercises (
    id                   SERIAL  PRIMARY KEY,
    workout_id           INTEGER NOT NULL REFERENCES hevy_workouts(id) ON DELETE CASCADE,
    exercise_template_id TEXT,
    title                TEXT    NOT NULL,
    notes                TEXT,
    exercise_index       INTEGER
);

CREATE TABLE IF NOT EXISTS hevy_sets (
    id               SERIAL  PRIMARY KEY,
    exercise_id      INTEGER NOT NULL REFERENCES hevy_exercises(id) ON DELETE CASCADE,
    set_index        INTEGER,
    set_type         TEXT,
    weight_kg        REAL,
    reps             INTEGER,
    duration_seconds INTEGER,
    distance_meters  REAL,
    rpe              REAL,
    estimated_1rm    REAL,
    performance_tag  TEXT    -- 'PR' | 'Better' | 'Neutral' | 'Worse'
);


-- -----------------------------------------------------------------------------
-- Recovery — source-agnostic
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS recovery (
    id                 SERIAL      PRIMARY KEY,
    user_id            INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    external_id        TEXT        NOT NULL,
    date               DATE        NOT NULL,
    source             TEXT        NOT NULL,
    score_state        TEXT,
    recovery_score     REAL,
    hrv_rmssd_milli    REAL,
    resting_heart_rate REAL,
    spo2_percentage    REAL,
    skin_temp_celsius  REAL,
    strain             REAL,
    daily_energy_kcal  REAL,
    synced_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, source, external_id)
);

CREATE TABLE IF NOT EXISTS sleep (
    id                           SERIAL      PRIMARY KEY,
    user_id                      INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    external_id                  TEXT        NOT NULL,
    date                         DATE        NOT NULL,
    source                       TEXT        NOT NULL,
    is_nap                       BOOLEAN     NOT NULL DEFAULT FALSE,
    score_state                  TEXT,
    start_time                   TIMESTAMPTZ,
    end_time                     TIMESTAMPTZ,
    total_in_bed_time_milli      INTEGER,
    total_awake_time_milli       INTEGER,
    total_light_sleep_milli      INTEGER,
    total_slow_wave_sleep_milli  INTEGER,
    total_rem_sleep_milli        INTEGER,
    disturbance_count            INTEGER,
    sleep_performance_percentage REAL,
    sleep_efficiency_percentage  REAL,
    respiratory_rate             REAL,
    synced_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, source, external_id)
);

CREATE TABLE IF NOT EXISTS activities (
    id               SERIAL      PRIMARY KEY,
    user_id          INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source           TEXT        NOT NULL,
    external_id      TEXT        NOT NULL,
    date             DATE        NOT NULL,
    sport_name       TEXT,
    sport_id         INTEGER,
    activity_category TEXT,                -- 'cardio' | 'strength' | 'flexibility' | 'sport' | 'other'
    score_state      TEXT,
    start_time       TIMESTAMPTZ,
    end_time         TIMESTAMPTZ,
    duration_seconds INTEGER,
    distance_meters  REAL,
    strain           REAL,
    energy_kcal      REAL,
    avg_heart_rate   INTEGER,
    max_heart_rate   INTEGER,
    zone_zero_milli  BIGINT,
    zone_one_milli   BIGINT,
    zone_two_milli   BIGINT,
    zone_three_milli BIGINT,
    zone_four_milli  BIGINT,
    zone_five_milli  BIGINT,
    synced_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, source, external_id)
);

-- Add activity_category to existing installs that were already migrated
ALTER TABLE activities ADD COLUMN IF NOT EXISTS activity_category TEXT;


-- -----------------------------------------------------------------------------
-- Migrate: rename cardio_workouts → activities (idempotent)
-- -----------------------------------------------------------------------------

DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_tables WHERE tablename = 'cardio_workouts' AND schemaname = 'public')
    AND NOT EXISTS (SELECT FROM pg_tables WHERE tablename = 'activities' AND schemaname = 'public')
    THEN
        ALTER TABLE cardio_workouts RENAME TO activities;
        ALTER INDEX IF EXISTS idx_cardio_workouts_user_date RENAME TO idx_activities_user_date;
        ALTER INDEX IF EXISTS idx_cardio_workouts_sport RENAME TO idx_activities_sport;
    END IF;
END $$;


-- -----------------------------------------------------------------------------
-- Body composition — source-agnostic
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS body_measurements (
    id                SERIAL      PRIMARY KEY,
    user_id           INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    external_id       TEXT        NOT NULL,
    measured_at       TIMESTAMPTZ NOT NULL,
    date              DATE        NOT NULL,
    source            TEXT        NOT NULL,
    weight_kg         REAL,
    fat_free_mass_kg  REAL,
    fat_ratio         REAL,
    fat_mass_kg       REAL,
    muscle_mass_kg    REAL,
    hydration_kg      REAL,
    bone_mass_kg      REAL,
    synced_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, source, external_id)
);


-- -----------------------------------------------------------------------------
-- Nutrition — Cronometer (or any future source)
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS nutrition_daily (
    id                     SERIAL      PRIMARY KEY,
    user_id                INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date                   DATE        NOT NULL,
    source                 TEXT        NOT NULL DEFAULT 'cronometer',
    energy_kcal            REAL,
    alcohol_g              REAL,
    caffeine_mg            REAL,
    oxalate_mg             REAL,
    phytate_mg             REAL,
    water_g                REAL,
    b1_thiamine_mg         REAL,
    b2_riboflavin_mg       REAL,
    b3_niacin_mg           REAL,
    b5_pantothenic_acid_mg REAL,
    b6_pyridoxine_mg       REAL,
    b12_cobalamin_ug       REAL,
    folate_ug              REAL,
    vitamin_a_ug           REAL,
    vitamin_c_mg           REAL,
    vitamin_d_iu           REAL,
    vitamin_e_mg           REAL,
    vitamin_k_ug           REAL,
    calcium_mg             REAL,
    copper_mg              REAL,
    iron_mg                REAL,
    magnesium_mg           REAL,
    manganese_mg           REAL,
    phosphorus_mg          REAL,
    potassium_mg           REAL,
    selenium_ug            REAL,
    sodium_mg              REAL,
    zinc_mg                REAL,
    net_carbs_g            REAL,
    carbs_g                REAL,
    fiber_g                REAL,
    insoluble_fiber_g      REAL,
    soluble_fiber_g        REAL,
    starch_g               REAL,
    sugars_g               REAL,
    added_sugars_g         REAL,
    fat_g                  REAL,
    cholesterol_mg         REAL,
    monounsaturated_g      REAL,
    polyunsaturated_g      REAL,
    saturated_g            REAL,
    trans_fats_g           REAL,
    omega3_g               REAL,
    ala_g                  REAL,
    dha_g                  REAL,
    epa_g                  REAL,
    omega6_g               REAL,
    aa_g                   REAL,
    la_g                   REAL,
    cystine_g              REAL,
    histidine_g            REAL,
    isoleucine_g           REAL,
    leucine_g              REAL,
    lysine_g               REAL,
    methionine_g           REAL,
    phenylalanine_g        REAL,
    protein_g              REAL,
    threonine_g            REAL,
    tryptophan_g           REAL,
    tyrosine_g             REAL,
    valine_g               REAL,
    completed              BOOLEAN,
    synced_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, date)
);


-- -----------------------------------------------------------------------------
-- Nutrition — Cronometer Servings / food-item level (CSV export)
-- Each row is one food item logged in a meal; no UNIQUE constraint because
-- the same food can appear multiple times in a day. Idempotency is handled
-- by DELETE-then-INSERT on the affected date range at sync time.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS nutrition_foods (
    id                     SERIAL      PRIMARY KEY,
    user_id                INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    -- date of the log entry; joined to nutrition_daily and workouts on this column
    date                   DATE        NOT NULL,
    -- time-of-day the item was logged (NULL when not present in export)
    logged_at              TIME,
    meal_group             TEXT,       -- e.g. 'Breakfast', 'Lunch', 'Dinner', 'Snack'
    food_name              TEXT        NOT NULL,
    amount                 TEXT,       -- raw string from CSV, e.g. "1 cup"
    category               TEXT,
    energy_kcal            REAL, alcohol_g REAL, caffeine_mg REAL, oxalate_mg REAL,
    phytate_mg REAL, water_g REAL, b1_thiamine_mg REAL, b2_riboflavin_mg REAL,
    b3_niacin_mg REAL, b5_pantothenic_acid_mg REAL, b6_pyridoxine_mg REAL,
    b12_cobalamin_ug REAL, folate_ug REAL, vitamin_a_ug REAL, vitamin_c_mg REAL,
    vitamin_d_iu REAL, vitamin_e_mg REAL, vitamin_k_ug REAL, calcium_mg REAL,
    copper_mg REAL, iron_mg REAL, magnesium_mg REAL, manganese_mg REAL,
    phosphorus_mg REAL, potassium_mg REAL, selenium_ug REAL, sodium_mg REAL,
    zinc_mg REAL, net_carbs_g REAL, carbs_g REAL, fiber_g REAL,
    insoluble_fiber_g REAL, soluble_fiber_g REAL, starch_g REAL, sugars_g REAL,
    added_sugars_g REAL, fat_g REAL, cholesterol_mg REAL, monounsaturated_g REAL,
    polyunsaturated_g REAL, saturated_g REAL, trans_fats_g REAL, omega3_g REAL,
    omega6_g REAL, ala_g REAL, dha_g REAL, epa_g REAL, aa_g REAL, la_g REAL,
    cystine_g REAL, histidine_g REAL, isoleucine_g REAL, leucine_g REAL,
    lysine_g REAL, methionine_g REAL, phenylalanine_g REAL, protein_g REAL,
    threonine_g REAL, tryptophan_g REAL, tyrosine_g REAL, valine_g REAL
);
CREATE INDEX IF NOT EXISTS idx_nutrition_foods_user_date ON nutrition_foods (user_id, date);


-- -----------------------------------------------------------------------------
-- Strength — Strong app (CSV export)
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS strong_workouts (
    id               SERIAL      PRIMARY KEY,
    user_id          INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    external_id      TEXT        NOT NULL,
    title            TEXT,
    started_at       TIMESTAMPTZ,
    duration_seconds INTEGER,
    synced_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, external_id)
);

CREATE TABLE IF NOT EXISTS strong_exercises (
    id             SERIAL  PRIMARY KEY,
    workout_id     INTEGER NOT NULL REFERENCES strong_workouts(id) ON DELETE CASCADE,
    title          TEXT    NOT NULL,
    notes          TEXT,
    exercise_index INTEGER
);

CREATE TABLE IF NOT EXISTS strong_sets (
    id               SERIAL  PRIMARY KEY,
    exercise_id      INTEGER NOT NULL REFERENCES strong_exercises(id) ON DELETE CASCADE,
    set_index        INTEGER,
    weight_kg        REAL,
    reps             INTEGER,
    duration_seconds INTEGER,
    distance_meters  REAL,
    rpe              REAL,
    estimated_1rm    REAL,
    performance_tag  TEXT
);

CREATE INDEX IF NOT EXISTS idx_strong_workouts_user ON strong_workouts (user_id, started_at);


-- -----------------------------------------------------------------------------
-- Agent — sessions, messages, insights
-- -----------------------------------------------------------------------------

-- A conversation session. Title is either auto-generated from the first message
-- or set by the user.
CREATE TABLE IF NOT EXISTS sessions (
    id           SERIAL      PRIMARY KEY,
    user_id      INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title        TEXT,
    summary      TEXT,
    session_type TEXT        NOT NULL DEFAULT 'chat'
                             CHECK (session_type IN ('chat', 'workout_builder')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Migrate: add session_type if upgrading from older schema
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS session_type TEXT NOT NULL DEFAULT 'chat'
    CHECK (session_type IN ('chat', 'workout_builder'));

ALTER TABLE sessions ADD COLUMN IF NOT EXISTS summary TEXT;

-- Full message history for a session. Tool calls are stored as role='tool'
-- with tool_name populated. This is the source of truth fed back into the
-- LangChain agent as chat_history on resume.
CREATE TABLE IF NOT EXISTS messages (
    id         SERIAL      PRIMARY KEY,
    session_id INTEGER     NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role       TEXT        NOT NULL,  -- 'human' | 'ai' | 'tool'
    content    TEXT        NOT NULL,
    tool_name  TEXT,                  -- populated when role = 'tool'
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS insights (
    id               SERIAL      PRIMARY KEY,
    user_id          INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id       INTEGER     REFERENCES sessions(id) ON DELETE SET NULL,
    correlative_tool TEXT        NOT NULL,
    insight          TEXT        NOT NULL,
    effect           TEXT        NOT NULL CHECK (effect IN ('positive','negative','neutral')),
    confidence       TEXT        NOT NULL CHECK (confidence IN ('strong','moderate')),
    date_derived     DATE        NOT NULL,
    status           TEXT        NOT NULL DEFAULT 'active'
                                 CHECK (status IN ('active','superseded','dismissed')),
    superseded_by    INTEGER     REFERENCES insights(id) ON DELETE SET NULL,
    pinned           BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


CREATE TABLE IF NOT EXISTS goals (
    id           SERIAL      PRIMARY KEY,
    user_id      INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id   INTEGER     REFERENCES sessions(id) ON DELETE SET NULL,
    raw_input    TEXT        NOT NULL,
    goal_text    TEXT        NOT NULL,
    domains      JSONB       NOT NULL DEFAULT '[]',
    target_date  DATE,
    status       TEXT        NOT NULL DEFAULT 'active'
                             CHECK (status IN ('active','achieved','abandoned')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS actions (
    id           SERIAL      PRIMARY KEY,
    goal_id      INTEGER     NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    user_id      INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action_text  TEXT        NOT NULL,
    metric       TEXT        NOT NULL,
    condition    TEXT        NOT NULL CHECK (condition IN ('less_than','greater_than','equals')),
    target_value NUMERIC     NOT NULL,
    data_source  TEXT        NOT NULL,
    frequency    TEXT        NOT NULL DEFAULT 'daily'
                             CHECK (frequency IN ('daily','weekly')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS action_compliance (
    id              SERIAL      PRIMARY KEY,
    action_id       INTEGER     NOT NULL REFERENCES actions(id) ON DELETE CASCADE,
    user_id         INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    week_start_date DATE        NOT NULL,
    target_value    NUMERIC     NOT NULL,
    actual_value    NUMERIC,          -- NULL means data was unavailable
    met             BOOLEAN,          -- NULL means data was unavailable
    checked_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (action_id, week_start_date)
);


-- -----------------------------------------------------------------------------
-- Indexes
-- -----------------------------------------------------------------------------

-- Health data — all queries are per-user and date-ranged
CREATE INDEX IF NOT EXISTS idx_hevy_workouts_user_start    ON hevy_workouts      (user_id, start_time);
CREATE INDEX IF NOT EXISTS idx_hevy_exercises_workout      ON hevy_exercises     (workout_id);
CREATE INDEX IF NOT EXISTS idx_hevy_sets_exercise          ON hevy_sets          (exercise_id);
CREATE INDEX IF NOT EXISTS idx_recovery_user_date          ON recovery           (user_id, date);
CREATE INDEX IF NOT EXISTS idx_sleep_user_date             ON sleep              (user_id, date);
CREATE INDEX IF NOT EXISTS idx_body_measurements_user_date ON body_measurements  (user_id, date);
CREATE INDEX IF NOT EXISTS idx_nutrition_daily_user_date   ON nutrition_daily    (user_id, date);
CREATE INDEX IF NOT EXISTS idx_activities_user_date ON activities (user_id, date);
CREATE INDEX IF NOT EXISTS idx_activities_sport     ON activities (user_id, sport_name);
CREATE INDEX IF NOT EXISTS idx_data_imports_user           ON user_data_imports  (user_id, data_type);

-- Agent — session lookup and message retrieval are the hot paths
CREATE INDEX IF NOT EXISTS idx_sessions_user_id           ON sessions  (user_id);
CREATE INDEX IF NOT EXISTS idx_messages_session_id        ON messages  (session_id);
CREATE INDEX IF NOT EXISTS idx_insights_user_status       ON insights  (user_id, status);
CREATE INDEX IF NOT EXISTS idx_insights_correlative       ON insights  (user_id, correlative_tool, status);
CREATE INDEX IF NOT EXISTS idx_goals_user_status          ON goals     (user_id, status);
CREATE INDEX IF NOT EXISTS idx_compliance_action_week     ON action_compliance (action_id, week_start_date);

-- Bloodwork / lab results (values encrypted at rest)
CREATE TABLE IF NOT EXISTS biomarkers (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    test_date       DATE NOT NULL,
    marker_name     TEXT NOT NULL,
    value           TEXT NOT NULL,
    unit            TEXT,
    reference_low   TEXT,
    reference_high  TEXT,
    status          TEXT,
    source          TEXT NOT NULL DEFAULT 'pdf_upload'
                        CHECK (source IN ('pdf_upload', 'photo', 'manual')),
    synced_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, test_date, marker_name)
);
CREATE INDEX IF NOT EXISTS idx_biomarkers_user_date ON biomarkers (user_id, test_date);

-- Migrate: drop protocols table — re-parent any protocol-owned actions to their grandparent goal
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'protocols') THEN
    UPDATE actions
    SET    goal_id     = p.goal_id,
           protocol_id = NULL
    FROM   protocols p
    WHERE  actions.protocol_id = p.id
      AND  actions.goal_id IS NULL;
  END IF;
END $$;

DROP TABLE IF EXISTS protocols CASCADE;

ALTER TABLE actions DROP COLUMN IF EXISTS protocol_id;
ALTER TABLE actions DROP CONSTRAINT IF EXISTS actions_check_parent;
ALTER TABLE actions ALTER COLUMN goal_id SET NOT NULL;
ALTER TABLE actions ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

CREATE INDEX IF NOT EXISTS idx_actions_goal_id ON actions (goal_id);

-- Migrate: session management columns
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_sessions_user_pinned ON sessions (user_id, pinned, updated_at DESC);

-- Migrate: add short title to goals and insights
ALTER TABLE goals    ADD COLUMN IF NOT EXISTS title TEXT;
ALTER TABLE insights ADD COLUMN IF NOT EXISTS title TEXT;

-- (updated_at added in actions table definition above)


-- -----------------------------------------------------------------------------
-- Progress Photos
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS progress_photos (
    id          SERIAL      PRIMARY KEY,
    user_id     INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    r2_key      TEXT        NOT NULL,
    taken_at    TIMESTAMPTZ NOT NULL,
    notes       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_progress_photos_user_taken ON progress_photos (user_id, taken_at DESC);


-- -----------------------------------------------------------------------------
-- Physique Analyses
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS physique_analyses (
    id             SERIAL       PRIMARY KEY,
    user_id        INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    photo_ids      INTEGER[]    NOT NULL,
    analysis_text  TEXT,
    model_version  TEXT         NOT NULL,
    status         TEXT         NOT NULL DEFAULT 'pending',
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_physique_analyses_user ON physique_analyses (user_id, created_at DESC);


-- -----------------------------------------------------------------------------
-- Views  (scoped to user_id — app layer always filters by user_id)
-- -----------------------------------------------------------------------------

CREATE OR REPLACE VIEW v_exercise_prs AS
WITH working_sets AS (
    SELECT
        s.estimated_1rm,
        s.weight_kg,
        s.reps,
        e.exercise_template_id,
        e.title        AS exercise_title,
        w.user_id,
        w.hevy_id      AS workout_hevy_id,
        w.title        AS workout_title,
        w.start_time
    FROM hevy_sets s
    JOIN hevy_exercises e ON s.exercise_id  = e.id
    JOIN hevy_workouts  w ON e.workout_id   = w.id
    WHERE s.estimated_1rm IS NOT NULL
      AND (s.set_type IS NULL OR s.set_type NOT IN ('warmup', 'dropset'))
),
ranked AS (
    SELECT *,
        ROW_NUMBER() OVER (
            PARTITION BY user_id, exercise_template_id
            ORDER BY estimated_1rm DESC, weight_kg DESC, start_time ASC
        ) AS rn
    FROM working_sets
)
SELECT
    user_id,
    exercise_template_id,
    exercise_title,
    estimated_1rm  AS pr_1rm_kg,
    weight_kg      AS pr_weight_kg,
    reps           AS pr_reps,
    workout_hevy_id,
    workout_title,
    start_time     AS pr_date
FROM ranked
WHERE rn = 1
ORDER BY pr_1rm_kg DESC;


CREATE OR REPLACE VIEW v_workout_1rm AS
WITH working_sets AS (
    SELECT
        s.estimated_1rm,
        s.weight_kg,
        s.reps,
        s.set_index,
        e.exercise_template_id,
        e.title       AS exercise_title,
        w.id          AS workout_id,
        w.user_id,
        w.hevy_id     AS workout_hevy_id,
        w.title       AS workout_title,
        w.start_time
    FROM hevy_sets s
    JOIN hevy_exercises e ON s.exercise_id = e.id
    JOIN hevy_workouts  w ON e.workout_id  = w.id
    WHERE s.estimated_1rm IS NOT NULL
      AND (s.set_type IS NULL OR s.set_type NOT IN ('warmup', 'dropset'))
),
ranked AS (
    SELECT *,
        ROW_NUMBER() OVER (
            PARTITION BY workout_id, exercise_template_id
            ORDER BY estimated_1rm DESC, weight_kg DESC, set_index ASC
        ) AS rn
    FROM working_sets
)
SELECT
    user_id,
    workout_hevy_id,
    workout_title,
    start_time            AS workout_date,
    exercise_template_id,
    exercise_title,
    estimated_1rm         AS session_best_1rm_kg,
    weight_kg             AS best_set_weight_kg,
    reps                  AS best_set_reps
FROM ranked
WHERE rn = 1
ORDER BY exercise_template_id, start_time;



CREATE OR REPLACE VIEW v_workout_performance AS
SELECT
    w.user_id,
    w.hevy_id                            AS workout_hevy_id,
    w.title                              AS workout_title,
    w.start_time::date                   AS workout_date,
    w.start_time,
    COUNT(s.id)                          AS total_sets,
    SUM(CASE WHEN s.performance_tag = 'PR'      THEN 1 ELSE 0 END) AS pr_sets,
    SUM(CASE WHEN s.performance_tag = 'Better'  THEN 1 ELSE 0 END) AS better_sets,
    SUM(CASE WHEN s.performance_tag = 'Neutral' THEN 1 ELSE 0 END) AS neutral_sets,
    SUM(CASE WHEN s.performance_tag = 'Worse'   THEN 1 ELSE 0 END) AS worse_sets,
    -- Baseline sets contribute NULL so they are excluded from the average.
    -- A workout consisting entirely of first-time exercises yields NULL here.
    ROUND(AVG(CASE
        WHEN s.performance_tag = 'PR'      THEN 3.0
        WHEN s.performance_tag = 'Better'  THEN 2.0
        WHEN s.performance_tag = 'Neutral' THEN 1.0
        WHEN s.performance_tag = 'Worse'   THEN 0.0
        -- 'Baseline' → implicit NULL, excluded from AVG
    END)::numeric, 2)                    AS performance_score,
    CASE
        WHEN BOOL_AND(s.performance_tag = 'Baseline')                THEN 'Baseline'
        WHEN MAX(CASE WHEN s.performance_tag = 'PR'     THEN 3 ELSE 0 END) = 3 THEN 'PR'
        WHEN MAX(CASE WHEN s.performance_tag = 'Better' THEN 2 ELSE 0 END) = 2 THEN 'Better'
        WHEN MAX(CASE WHEN s.performance_tag = 'Worse'  THEN 1 ELSE 0 END) = 1 THEN 'Neutral'
        ELSE 'Worse'
    END                                  AS best_tag,
    -- New column added at end (CREATE OR REPLACE VIEW requires new cols at the end)
    SUM(CASE WHEN s.performance_tag = 'Baseline' THEN 1 ELSE 0 END) AS baseline_sets
FROM hevy_workouts w
JOIN hevy_exercises e ON e.workout_id  = w.id
JOIN hevy_sets      s ON s.exercise_id = e.id
WHERE (s.set_type IS NULL OR s.set_type NOT IN ('warmup', 'dropset'))
GROUP BY w.id
ORDER BY w.start_time DESC;


-- -----------------------------------------------------------------------------
-- Token & tool usage tracking
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- Form analysis
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS form_analyses (
    id                    SERIAL       PRIMARY KEY,
    user_id               INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    exercise_name         TEXT         NOT NULL,
    video_date            DATE         NOT NULL DEFAULT CURRENT_DATE,
    frame_count           INTEGER,
    overall_rating        TEXT         CHECK (overall_rating IN ('good', 'needs_work', 'safety_concern')),
    findings              JSONB,
    cues                  JSONB,
    recovery_score_day_of NUMERIC,
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_form_analyses_user_id ON form_analyses (user_id);

-- Monthly token consumption per user (aggregated across all queries)
CREATE TABLE IF NOT EXISTS token_usage (
    user_id     INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    period      TEXT        NOT NULL,  -- 'YYYY-MM'
    tokens_used INTEGER     NOT NULL DEFAULT 0,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, period)
);

-- Per-tool invocation tracking at daily granularity
-- Stores last input hash + cached result for confirmation flow on re-runs
CREATE TABLE IF NOT EXISTS tool_usage (
    user_id          INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tool_name        TEXT        NOT NULL,
    date             TEXT        NOT NULL,  -- 'YYYY-MM-DD'
    month            TEXT        NOT NULL,  -- 'YYYY-MM'
    invocations      INTEGER     NOT NULL DEFAULT 0,
    tokens_used      INTEGER     NOT NULL DEFAULT 0,
    last_input_hash  TEXT,                  -- 16-char SHA-256 prefix of normalised inputs
    last_result      TEXT,                  -- JSON-serialised cached result for confirmation modal
    last_invoked_at  TIMESTAMPTZ,
    PRIMARY KEY (user_id, tool_name, date)
);


-- -----------------------------------------------------------------------------
-- Workout Builder — training programs
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS training_programs (
    id                        UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                   INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    version                   INTEGER     NOT NULL DEFAULT 1,
    name                      TEXT        NOT NULL,
    type                      TEXT        NOT NULL DEFAULT 'manual'
                                          CHECK (type IN ('hevy', 'manual')),
    goal_type                 TEXT        CHECK (goal_type IN ('cut', 'bulk', 'recomp', 'strength', 'athletic')),
    training_iq_at_generation TEXT        CHECK (training_iq_at_generation IN ('beginner', 'novice', 'intermediate', 'advanced', 'elite')),
    blocks                    JSONB       NOT NULL,
    hevy_synced_at            TIMESTAMPTZ,
    pdf_r2_key                TEXT,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_active                 BOOLEAN     NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS idx_training_programs_user
    ON training_programs (user_id, created_at DESC);

-- Enforce at most one active program per user
CREATE UNIQUE INDEX IF NOT EXISTS idx_training_programs_one_active
    ON training_programs (user_id) WHERE (is_active = TRUE);


-- -----------------------------------------------------------------------------
-- Workout Builder — training blocks (Advanced / Elite users only)
-- -----------------------------------------------------------------------------

-- Date-bounded training periods. Workouts are NOT foreign-keyed here;
-- block analysis queries workouts by date range instead.
CREATE TABLE IF NOT EXISTS training_blocks (
    id          SERIAL      PRIMARY KEY,
    user_id     INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT        NOT NULL,
    goal        TEXT        NOT NULL,  -- open text, e.g. "Build upper body hypertrophy base"
    start_date  DATE        NOT NULL,
    end_date    DATE,                  -- NULL = ongoing block
    notes       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_training_blocks_user
    ON training_blocks (user_id, start_date DESC);


-- -----------------------------------------------------------------------------
-- Canonical exercise library (shared by Manual and Strong modes)
-- Populated by db/seed_exercises.sql on first run.
-- Hevy has its own exercise_template_id from the API and does not use this table.
-- -----------------------------------------------------------------------------

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS exercises (
    id               UUID        PRIMARY KEY,
    name             TEXT        NOT NULL UNIQUE,
    aliases          TEXT[]      NOT NULL DEFAULT '{}',
    muscle_group     TEXT        NOT NULL,
    muscles_targeted TEXT[]      NOT NULL DEFAULT '{}',
    movement_pattern TEXT,
    equipment        TEXT,
    source           TEXT        NOT NULL DEFAULT 'adonis' CHECK (source IN ('adonis', 'user')),
    created_by       INTEGER     REFERENCES users(id) ON DELETE SET NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_exercises_name         ON exercises (name);
CREATE INDEX IF NOT EXISTS idx_exercises_muscle_group ON exercises (muscle_group);
CREATE INDEX IF NOT EXISTS idx_exercises_source       ON exercises (source);
CREATE INDEX IF NOT EXISTS idx_exercises_name_trgm    ON exercises USING GIN (name gin_trgm_ops);


-- -----------------------------------------------------------------------------
-- Hevy exercise template catalog (per user: includes the account's custom exercises)
-- Cached from GET /v1/exercise_templates by sync/hevy_templates.py; used to match
-- parsed workout exercises to a Hevy exercise before pushing to Hevy.
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS hevy_exercise_templates (
    user_id              INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    template_id          TEXT        NOT NULL,
    title                TEXT        NOT NULL,
    exercise_type        TEXT,       -- 'weight_reps' | 'reps_only' | 'duration' | ...
    primary_muscle_group TEXT,
    equipment            TEXT,
    is_custom            BOOLEAN     NOT NULL DEFAULT FALSE,
    synced_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, template_id)
);

CREATE INDEX IF NOT EXISTS idx_hevy_templates_title_trgm
    ON hevy_exercise_templates USING GIN (lower(title) gin_trgm_ops);


-- -----------------------------------------------------------------------------
-- Manual workout logging
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS manual_workouts (
    id         SERIAL      PRIMARY KEY,
    user_id    INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT,
    notes      TEXT,
    start_time TIMESTAMPTZ,
    logged_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_manual_workouts_user ON manual_workouts (user_id, start_time DESC);

CREATE TABLE IF NOT EXISTS manual_exercises (
    id             SERIAL  PRIMARY KEY,
    workout_id     INTEGER NOT NULL REFERENCES manual_workouts(id) ON DELETE CASCADE,
    exercise_id    UUID    REFERENCES exercises(id),
    title          TEXT    NOT NULL,
    notes          TEXT,
    exercise_index INTEGER
);
CREATE INDEX IF NOT EXISTS idx_manual_exercises_workout ON manual_exercises (workout_id);

CREATE TABLE IF NOT EXISTS manual_sets (
    id               SERIAL  PRIMARY KEY,
    exercise_id      INTEGER NOT NULL REFERENCES manual_exercises(id) ON DELETE CASCADE,
    set_index        INTEGER,
    set_type         TEXT,
    weight_kg        REAL,
    reps             INTEGER,
    rpe              REAL,
    estimated_1rm    REAL,
    performance_tag  TEXT
);
CREATE INDEX IF NOT EXISTS idx_manual_sets_exercise ON manual_sets (exercise_id);

-- Migration: replace manual_exercise_templates placeholder with canonical exercises table.
-- On a fresh DB these are no-ops (columns don't exist yet).
-- On an existing DB this drops the old text FK, adds the UUID FK, and removes the old table.
ALTER TABLE manual_exercises DROP COLUMN IF EXISTS exercise_template_id;
ALTER TABLE manual_exercises ADD COLUMN IF NOT EXISTS exercise_id UUID REFERENCES exercises(id);
DROP TABLE IF EXISTS manual_exercise_templates;

-- Migration: add ON DELETE SET NULL to exercises.created_by if the constraint is missing.
-- User-contributed exercises remain in the library when the user account is deleted.
DO $$ BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.referential_constraints rc
        JOIN information_schema.key_column_usage kcu
            ON rc.constraint_name = kcu.constraint_name
        WHERE kcu.table_name = 'exercises'
          AND kcu.column_name = 'created_by'
          AND rc.delete_rule = 'SET NULL'
    ) THEN
        ALTER TABLE exercises DROP CONSTRAINT IF EXISTS exercises_created_by_fkey;
        ALTER TABLE exercises ADD CONSTRAINT exercises_created_by_fkey
            FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL;
    END IF;
END $$;
