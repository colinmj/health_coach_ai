-- Migrate training_programs.type to hevy-only.
-- Existing manual programs are upgraded to hevy so the new CHECK constraint passes.

UPDATE training_programs SET type = 'hevy' WHERE type = 'manual';
