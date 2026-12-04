-- Day 12: the result of running the repo's tests on the fix (before and after).
ALTER TABLE bugfix_plans ADD COLUMN IF NOT EXISTS test_summary text;