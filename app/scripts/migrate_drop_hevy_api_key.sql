-- Remove api_key Hevy integrations.
-- Users who only had an api_key row (no OAuth row) lose their workout_source.

UPDATE users
    SET workout_source = NULL
WHERE id IN (
    SELECT DISTINCT user_id FROM user_integrations
    WHERE source = 'hevy' AND auth_type = 'api_key'
) AND id NOT IN (
    SELECT DISTINCT user_id FROM user_integrations
    WHERE source = 'hevy' AND auth_type = 'oauth' AND is_active = TRUE
);

DELETE FROM user_integrations WHERE source = 'hevy' AND auth_type = 'api_key';
