-- Migration: drop manual-workout and Strong tables, clear legacy workout_source values.
-- Run once after taking a database backup. Safe to run on an empty database.

DROP TABLE IF EXISTS manual_sets      CASCADE;
DROP TABLE IF EXISTS manual_exercises CASCADE;
DROP TABLE IF EXISTS manual_workouts  CASCADE;
DROP TABLE IF EXISTS strong_sets      CASCADE;
DROP TABLE IF EXISTS strong_exercises CASCADE;
DROP TABLE IF EXISTS strong_workouts  CASCADE;

-- Clear legacy workout_source values that are no longer valid.
UPDATE users SET workout_source = NULL WHERE workout_source IN ('manual', 'strong');
