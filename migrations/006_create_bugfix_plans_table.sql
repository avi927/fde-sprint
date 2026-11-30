-- Bug-fix plans: what the agent proposed, so an approval pushes exactly what a human reviewed.
-- No ticket text and no names are stored: only the bug id, the code change and its metadata.
CREATE TABLE IF NOT EXISTS bugfix_plans (
    id               bigserial    PRIMARY KEY,
    bug_id           integer      NOT NULL,
    status           text         NOT NULL DEFAULT 'proposed'
                     CHECK (status IN ('proposed', 'approved', 'rejected')),
    base_branch      text         NOT NULL,
    file_path        text         NOT NULL CHECK (file_path LIKE 'app/%' AND file_path NOT LIKE '%..%'),
    symbol           text         NOT NULL,
    base_sha256      text         NOT NULL,  -- fingerprint of the file the fix was made against
    diff             text         NOT NULL,
    patched_content  text         NOT NULL,  -- the full new file, exactly as it will be pushed
    explanation      text         NOT NULL,
    confidence       text         NOT NULL,
    model            text         NOT NULL,
    prompt_versions  jsonb        NOT NULL,
    input_tokens     integer      NOT NULL,
    output_tokens    integer      NOT NULL,
    created_at       timestamptz  NOT NULL DEFAULT now(),
    decided_at       timestamptz
);

CREATE INDEX IF NOT EXISTS bugfix_plans_bug_id_idx ON bugfix_plans (bug_id);