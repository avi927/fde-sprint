-- Day 11: remember what happened after approval (published PR or failure).
-- Status flow: proposed -> approved -> published | failed, or proposed -> rejected.
ALTER TABLE bugfix_plans
    ADD COLUMN IF NOT EXISTS branch        text,
    ADD COLUMN IF NOT EXISTS pr_url        text,
    ADD COLUMN IF NOT EXISTS publish_error text;

ALTER TABLE bugfix_plans DROP CONSTRAINT IF EXISTS bugfix_plans_status_check;
ALTER TABLE bugfix_plans ADD CONSTRAINT bugfix_plans_status_check
    CHECK (status IN ('proposed', 'approved', 'rejected', 'published', 'failed'));