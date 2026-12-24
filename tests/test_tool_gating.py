"""Tests for build_tools, build_workout_builder_tools, and source_map gating."""

import os
from contextlib import contextmanager
from unittest.mock import patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _tool_names(tools: list) -> set[str]:
    return {t.name for t in tools}


# ---------------------------------------------------------------------------
# build_tools — domain-based gating
# ---------------------------------------------------------------------------

class TestBuildTools:
    def test_empty_source_map_returns_only_domain_free_tools(self):
        from agent.tools import build_tools

        names = _tool_names(build_tools({}))

        # domain-free tools always present
        assert "create_goal" in names
        assert "get_goals" in names
        assert "analyze_correlation" in names
        assert "get_form_analyses" in names

        # strength tools absent
        assert "get_exercise_prs" not in names
        assert "get_workout_performance" not in names
        assert "get_exercise_list" not in names
        assert "get_recent_workouts" not in names
        assert "create_hevy_routine" not in names

        # recovery tools absent
        assert "get_recovery" not in names
        assert "get_sleep" not in names

        # cross-domain tools absent
        assert "get_hrv_vs_performance" not in names
        assert "get_nutrition_vs_performance" not in names

    def test_strength_only_adds_hevy_tools(self):
        from agent.tools import build_tools

        names = _tool_names(build_tools({"strength": "hevy"}))

        # strength tools present
        assert "get_exercise_prs" in names
        assert "get_workout_performance" in names
        assert "get_exercise_list" in names
        assert "get_recent_workouts" in names
        assert "create_hevy_routine" in names
        assert "get_lift_progression" in names
        assert "get_form_progression" in names
        assert "get_form_vs_strength" in names

        # recovery tools still absent
        assert "get_recovery" not in names
        assert "get_sleep" not in names

        # cross-domain tools requiring recovery still absent
        assert "get_hrv_vs_performance" not in names
        assert "get_sleep_vs_performance" not in names

    def test_strength_and_recovery_adds_cross_domain_tools(self):
        from agent.tools import build_tools

        names = _tool_names(build_tools({"strength": "hevy", "recovery": "whoop"}))

        # recovery tools present
        assert "get_recovery" in names
        assert "get_sleep" in names
        assert "get_activities" in names

        # cross-domain tools present
        assert "get_hrv_vs_performance" in names
        assert "get_sleep_vs_performance" in names
        assert "get_activity_vs_strength" in names
        assert "get_performance_drivers" in names

        # nutrition-requiring tools still absent
        assert "get_nutrition" not in names
        assert "get_nutrition_vs_performance" not in names

    def test_all_sources_returns_full_tool_set(self):
        from agent.tools import build_tools

        all_sources = {
            "strength": "hevy",
            "recovery": "whoop",
            "body_composition": "withings",
            "nutrition": "cronometer",
            "bloodwork": "bloodwork",
        }
        names = _tool_names(build_tools(all_sources))

        # spot check: all major categories present
        assert "get_exercise_prs" in names
        assert "get_recovery" in names
        assert "get_body_composition" in names
        assert "get_nutrition" in names
        assert "get_biomarkers" in names
        assert "get_nutrition_vs_performance" in names
        assert "get_food_vs_performance" in names
        assert "get_energy_balance_vs_weight" in names


# ---------------------------------------------------------------------------
# build_workout_builder_tools — recovery is optional
# ---------------------------------------------------------------------------

class TestBuildWorkoutBuilderTools:
    def test_no_recovery_excludes_get_recovery(self):
        from agent.subagents.workout_builder.agent import build_workout_builder_tools

        names = _tool_names(build_workout_builder_tools({}))
        assert "get_recovery" not in names

        # core tools always present
        assert "get_training_profile" in names
        assert "save_training_program" in names
        assert "get_training_programs" in names
        assert "sync_program_to_hevy" in names
        assert "get_exercise_list" in names
        assert "get_exercise_prs" in names

    def test_with_recovery_includes_get_recovery(self):
        from agent.subagents.workout_builder.agent import build_workout_builder_tools

        names = _tool_names(build_workout_builder_tools({"strength": "hevy", "recovery": "whoop"}))
        assert "get_recovery" in names
        assert "get_training_profile" in names

    def test_core_tool_count(self):
        from agent.subagents.workout_builder.agent import build_workout_builder_tools

        without_recovery = build_workout_builder_tools({})
        with_recovery = build_workout_builder_tools({"recovery": "whoop"})
        assert len(with_recovery) == len(without_recovery) + 1


# ---------------------------------------------------------------------------
# OAuth callback sets users.workout_source = 'hevy'
# ---------------------------------------------------------------------------

_TEST_TOKEN_KEY = None


@pytest.fixture(autouse=True, scope="module")
def _token_key_env():
    from cryptography.fernet import Fernet
    global _TEST_TOKEN_KEY
    _TEST_TOKEN_KEY = Fernet.generate_key().decode()


class TestOAuthSetsWorkoutSource:
    def test_hevy_oauth_callback_sets_workout_source(self, db):
        """store_oauth_tokens must set users.workout_source = 'hevy' for the user."""
        from cryptography.fernet import Fernet
        key = Fernet.generate_key().decode()
        user_id = db._test_ids["user_id"]

        fake_tokens = {
            "access_token": "tok",
            "refresh_token": "ref",
            "expires_in": 3600,
        }

        @contextmanager
        def _get_conn():
            yield db

        with patch.dict(os.environ, {"TOKEN_ENCRYPTION_KEY": key}), \
             patch("integrations.oauth.get_connection") as mock_gc, \
             patch.object(db, "commit"):
            mock_gc.side_effect = _get_conn

            from integrations.oauth import store_oauth_tokens
            store_oauth_tokens(user_id, "hevy", fake_tokens)

        row = db.execute(
            "SELECT workout_source FROM users WHERE id = %s", (user_id,)
        ).fetchone()
        assert row["workout_source"] == "hevy"
