-- Day 16: one job per bug, created by the Azure DevOps webhook and run by the worker.
-- Only the bug id and the job's state are stored: no ticket text, no names.
-- Status flow: queued -> running -> planned | skipped | failed  (running -> queued = retry later)
CREATE TABLE IF NOT EXISTS bugfix_jobs (
    id           bigserial    PRIMARY KEY,
    bug_id       integer      NOT NULL UNIQUE CHECK (bug_id > 0),
    status       text         NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued', 'running', 'planned', 'skipped', 'failed')),
    source       text         NOT NULL DEFAULT 'webhook',
    plan_id      bigint       REFERENCES bugfix_plans (id),
    attempts     integer      NOT NULL DEFAULT 0,
    last_error   text,
    created_at   timestamptz  NOT NULL DEFAULT now(),
    started_at   timestamptz,
    finished_at  timestamptz
);

CREATE INDEX IF NOT EXISTS bugfix_jobs_queued_idx ON bugfix_jobs (created_at) WHERE status = 'queued';