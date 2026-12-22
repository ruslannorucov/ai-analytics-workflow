-- 017: A step can be cancelled. When a person stops a run, the step it was working on
-- (or waiting for approval in) ends as 'cancelled', not as 'failed': nothing went wrong.
-- app.runs has allowed the status 'cancelled' since migration 003.

ALTER TABLE app.run_steps DROP CONSTRAINT run_steps_status_check;
ALTER TABLE app.run_steps ADD CONSTRAINT run_steps_status_check CHECK (status IN (
    'pending', 'running', 'awaiting_approval', 'needs_review', 'completed', 'failed', 'rejected',
    'skipped', 'cancelled'));
