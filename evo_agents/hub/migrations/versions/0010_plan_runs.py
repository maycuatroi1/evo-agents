"""Plan runs, the decisions their agents ask, and the notifications that tell the owner."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TIMEOUT_SECONDS = (5 * 60, 240 * 60)
PLAN_TIMEOUT_SECONDS = 24 * 60 * 60
MAX_REPOS = 50
MAX_QUESTION_CHARS = 2000
MAX_CONTEXT_BYTES = 16 * 1024
MAX_OPTIONS_BYTES = 16 * 1024
MAX_ANSWER_BYTES = 4 * 1024  # leaves room in the inbox message (8 KiB) for the question and the option
MAX_BODY_BYTES = 16 * 1024
MAX_DELIVERY_ATTEMPTS = 5
OPTIONS = (2, 6)
OPTION_KEY = "^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$"

KINDS = "('step', 'plan')"
STATES = (
    "('queued', 'leased', 'running', 'interactive', 'verifying', 'waiting', 'review', 'parked', 'done', 'failed', "
    "'lost', 'cancelled')"
)
HELD = "('leased', 'running', 'interactive', 'verifying', 'waiting')"
ACTIVE = "('queued', 'leased', 'running', 'interactive', 'verifying', 'waiting', 'review', 'parked')"
CATEGORIES = "('deploy', 'delete_data', 'live_migration', 'external_send', 'spend_money', 'architecture', 'scope')"
DECISION_STATES = "('open', 'answered', 'expired', 'cancelled')"
NOTIFICATION_KINDS = "('decision', 'notice')"
NOTICE_KINDS = "('push_default_branch', 'merge_default_branch', 'plan_finished', 'run_failed')"
DELIVERY_STATES = "('pending', 'delivered', 'failed')"
STATES_0009 = (
    "('queued', 'leased', 'running', 'interactive', 'verifying', 'review', 'done', 'failed', 'lost', 'cancelled')"
)
HELD_0009 = "('leased', 'running', 'interactive', 'verifying')"
ACTIVE_0009 = "('queued', 'leased', 'running', 'interactive', 'verifying', 'review')"

ONE_LINE = r"^[^\\x00-\\x1f\\x7f]{1,200}$"
BAD_REPO = (
    rf'lax $[*] ? (!(@.type() == "object") || !(@.repo.type() == "string") || !(@.repo like_regex "{ONE_LINE}") '
    r'|| (exists(@.branch) && !(@.branch.type() == "null" '
    rf'|| (@.branch.type() == "string" && @.branch like_regex "{ONE_LINE}"))))'
)
BAD_OPTION = (
    rf'lax $[*] ? (!(@.type() == "object") || !(@.key.type() == "string") || !(@.key like_regex "{OPTION_KEY}") '
    rf'|| !(@.label.type() == "string") || !(@.label like_regex "{ONE_LINE}") '
    r'|| (exists(@.description) && !(@.description.type() == "string" || @.description.type() == "null")) '
    r'|| (exists(@.recommended) && !(@.recommended.type() == "boolean")))'
)


def _line(column: str, limit: int) -> str:
    return rf"char_length({column}) BETWEEN 1 AND {limit} AND {column} !~ '[\x01-\x1f\x7f]'"


UPGRADE = (
    f"""
    ALTER TABLE runs
        ADD COLUMN kind text NOT NULL DEFAULT 'step' CHECK (kind IN {KINDS}),
        ADD COLUMN repos jsonb CHECK (jsonb_typeof(repos) = 'array'
                                      AND jsonb_array_length(repos) BETWEEN 1 AND {MAX_REPOS}
                                      AND NOT jsonb_path_exists(repos, '{BAD_REPO}')),
        ADD COLUMN model text CHECK ({_line("model", 200)}),
        ADD COLUMN run_seconds integer NOT NULL DEFAULT 0 CHECK (run_seconds >= 0),
        ADD COLUMN counted_at timestamptz,
        ADD COLUMN waiting_since timestamptz,
        ADD COLUMN parked_at timestamptz,
        ADD COLUMN resume_of_run_id bigint REFERENCES runs (id) ON DELETE RESTRICT,
        ALTER COLUMN step_key DROP NOT NULL,
        ALTER COLUMN repo DROP NOT NULL,
        DROP CONSTRAINT runs_state_check,
        ADD CONSTRAINT runs_state_check CHECK (state IN {STATES}),
        DROP CONSTRAINT runs_timeout_s_check,
        ADD CONSTRAINT runs_timeout_s_check CHECK (
            timeout_s BETWEEN {TIMEOUT_SECONDS[0]}
                          AND CASE kind WHEN 'plan' THEN {PLAN_TIMEOUT_SECONDS} ELSE {TIMEOUT_SECONDS[1]} END),
        DROP CONSTRAINT runs_check6,
        ADD CONSTRAINT runs_held_lease_check CHECK (state NOT IN {HELD} OR lease_expires_at IS NOT NULL),
        ADD CONSTRAINT runs_kind_step_key_check CHECK ((kind = 'plan') = (step_key IS NULL)),
        ADD CONSTRAINT runs_kind_repo_check CHECK ((kind = 'plan') = (repo IS NULL)),
        ADD CONSTRAINT runs_kind_repos_check CHECK ((kind = 'plan') = (repos IS NOT NULL)),
        ADD CONSTRAINT runs_waiting_check CHECK (state <> 'waiting' OR waiting_since IS NOT NULL),
        ADD CONSTRAINT runs_parked_check CHECK (state <> 'parked' OR parked_at IS NOT NULL),
        ADD CONSTRAINT runs_resume_check CHECK (resume_of_run_id IS NULL OR (kind = 'plan' AND resume_of_run_id <> id))
    """,
    "DROP INDEX runs_active_step_key",
    f"CREATE UNIQUE INDEX runs_active_step_key ON runs (project_id, plan_id, step_key) "
    f"WHERE kind = 'step' AND state IN {ACTIVE}",
    f"CREATE UNIQUE INDEX runs_active_plan_key ON runs (project_id, plan_id) WHERE kind = 'plan' AND state IN {ACTIVE}",
    "DROP INDEX runs_lease_idx",
    f"CREATE INDEX runs_lease_idx ON runs (lease_expires_at) WHERE state IN {HELD}",
    "CREATE INDEX runs_waiting_idx ON runs (waiting_since) WHERE state = 'waiting'",
    "CREATE INDEX runs_parked_idx ON runs (parked_at) WHERE state = 'parked'",
    f"""
    CREATE TABLE decisions (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        run_id bigint NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
        project_id bigint NOT NULL REFERENCES projects (id) ON DELETE RESTRICT,
        plan_id text NOT NULL,
        step_key text CHECK ({_line("step_key", 200)}),
        category text NOT NULL CHECK (category IN {CATEGORIES}),
        question text NOT NULL CHECK (char_length(question) BETWEEN 1 AND {MAX_QUESTION_CHARS}),
        context text CHECK (octet_length(context) BETWEEN 1 AND {MAX_CONTEXT_BYTES}),
        options jsonb NOT NULL CHECK (jsonb_typeof(options) = 'array'
                                      AND jsonb_array_length(options) BETWEEN {OPTIONS[0]} AND {OPTIONS[1]}
                                      AND octet_length(CAST(options AS text)) <= {MAX_OPTIONS_BYTES}
                                      AND NOT jsonb_path_exists(options, '{BAD_OPTION}')
                                      AND jsonb_array_length(
                                          jsonb_path_query_array(options, '$[*] ? (@.recommended == true)')) <= 1),
        state text NOT NULL DEFAULT 'open' CHECK (state IN {DECISION_STATES}),
        answer_option text CHECK (answer_option IS NULL  -- else the key of one of the options
                                  OR (answer_option ~ '{OPTION_KEY}'
                                      AND options @> jsonb_build_array(jsonb_build_object('key', answer_option)))),
        answer_text text CHECK (octet_length(answer_text) BETWEEN 1 AND {MAX_ANSWER_BYTES}),
        answered_by bigint REFERENCES users (id) ON DELETE RESTRICT,
        asked_at timestamptz NOT NULL DEFAULT now(),
        answered_at timestamptz,
        delivered_at timestamptz,  -- when the worker handed the answer to the agent
        CHECK ((state = 'answered') = (answered_at IS NOT NULL)),
        CHECK ((state = 'answered') = (answered_by IS NOT NULL)),
        CHECK ((state = 'answered') = (answer_option IS NOT NULL OR answer_text IS NOT NULL)),
        CHECK (answered_at >= asked_at),
        CHECK (delivered_at IS NULL OR (answered_at IS NOT NULL AND delivered_at >= answered_at))
    )
    """,
    "CREATE INDEX decisions_project_idx ON decisions (project_id, id DESC)",
    "CREATE INDEX decisions_run_idx ON decisions (run_id, id)",
    "CREATE INDEX decisions_open_idx ON decisions (run_id) WHERE state = 'open'",
    "ALTER TABLE run_inbox ADD COLUMN decision_id bigint REFERENCES decisions (id) ON DELETE CASCADE",
    f"""
    CREATE TABLE notifications (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        kind text NOT NULL CHECK (kind IN {NOTIFICATION_KINDS}),
        notice_kind text CHECK (notice_kind IN {NOTICE_KINDS}),
        project_id bigint REFERENCES projects (id) ON DELETE CASCADE,
        run_id bigint REFERENCES runs (id) ON DELETE CASCADE,
        decision_id bigint REFERENCES decisions (id) ON DELETE CASCADE,
        title text NOT NULL CHECK ({_line("title", 200)}),
        body text CHECK (octet_length(body) BETWEEN 1 AND {MAX_BODY_BYTES}),
        details jsonb CHECK (jsonb_typeof(details) = 'object'),
        link text CHECK (char_length(link) <= 2000 AND link ~ '^/([^/]|$)'),  -- a path of the hub's own site
        created_at timestamptz NOT NULL DEFAULT now(),
        read_at timestamptz CHECK (read_at >= created_at),
        CHECK ((kind = 'decision') = (decision_id IS NOT NULL)),
        CHECK ((kind = 'notice') = (notice_kind IS NOT NULL))
    )
    """,
    "CREATE INDEX notifications_user_idx ON notifications (user_id, id DESC)",
    "CREATE INDEX notifications_unread_idx ON notifications (user_id) WHERE read_at IS NULL",
    "CREATE UNIQUE INDEX notifications_decision_key ON notifications (decision_id, user_id) "
    "WHERE decision_id IS NOT NULL",
    """
    CREATE TABLE notification_channels (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        kind text NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_-]{0,31}$' AND kind <> 'web'),
        config jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(config) = 'object'),
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (user_id, kind)
    )
    """,
    f"""
    CREATE TABLE notification_deliveries (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        notification_id bigint NOT NULL REFERENCES notifications (id) ON DELETE CASCADE,
        channel_id bigint REFERENCES notification_channels (id) ON DELETE CASCADE,  -- NULL: the web
        state text NOT NULL DEFAULT 'pending' CHECK (state IN {DELIVERY_STATES}),
        attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND {MAX_DELIVERY_ATTEMPTS}),
        next_at timestamptz NOT NULL DEFAULT now(),
        last_error text CHECK (char_length(last_error) BETWEEN 1 AND 2000),
        created_at timestamptz NOT NULL DEFAULT now(),
        delivered_at timestamptz,
        CHECK ((state = 'delivered') = (delivered_at IS NOT NULL)),
        CHECK (state <> 'failed' OR last_error IS NOT NULL)
    )
    """,
    "CREATE UNIQUE INDEX notification_deliveries_channel_key ON notification_deliveries (notification_id, channel_id)",
    "CREATE UNIQUE INDEX notification_deliveries_web_key ON notification_deliveries (notification_id) "
    "WHERE channel_id IS NULL",
    "CREATE INDEX notification_deliveries_due_idx ON notification_deliveries (next_at) WHERE state = 'pending'",
)

DOWNGRADE = (
    "ALTER TABLE run_inbox DROP COLUMN decision_id",
    "DROP TABLE notification_deliveries, notification_channels, notifications, decisions",
    "DELETE FROM runs WHERE kind = 'plan'",
    "UPDATE runs SET state = 'running' WHERE state = 'waiting'",
    "UPDATE runs SET state = 'cancelled', finished_at = now(), lease_expires_at = NULL WHERE state = 'parked'",
    "DROP INDEX runs_active_plan_key, runs_waiting_idx, runs_parked_idx, runs_active_step_key, runs_lease_idx",
    f"CREATE UNIQUE INDEX runs_active_step_key ON runs (project_id, plan_id, step_key) WHERE state IN {ACTIVE_0009}",
    f"CREATE INDEX runs_lease_idx ON runs (lease_expires_at) WHERE state IN {HELD_0009}",
    f"""
    ALTER TABLE runs
        DROP CONSTRAINT runs_state_check,
        ADD CONSTRAINT runs_state_check CHECK (state IN {STATES_0009}),
        DROP CONSTRAINT runs_held_lease_check,
        ADD CONSTRAINT runs_check6 CHECK (state NOT IN {HELD_0009} OR lease_expires_at IS NOT NULL),
        DROP CONSTRAINT runs_timeout_s_check,
        ADD CONSTRAINT runs_timeout_s_check CHECK (timeout_s BETWEEN {TIMEOUT_SECONDS[0]} AND {TIMEOUT_SECONDS[1]}),
        DROP COLUMN kind,
        DROP COLUMN repos,
        DROP COLUMN model,
        DROP COLUMN run_seconds,
        DROP COLUMN counted_at,
        DROP COLUMN waiting_since,
        DROP COLUMN parked_at,
        DROP COLUMN resume_of_run_id,
        ALTER COLUMN step_key SET NOT NULL,
        ALTER COLUMN repo SET NOT NULL
    """,
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE:
        op.execute(statement)
