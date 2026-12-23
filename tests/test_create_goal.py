"""Tests for the create_goal tool: actions are optional, conflicts are skipped."""

import datetime
import json
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage

import agent.tools.goals as goal_tools
from agent.context import _format_goals_lines
from analytics.goals import get_goals_with_actions


def _action(metric: str, source: str = "nutrition") -> dict:
    return {
        "action_text": f"Track {metric}",
        "metric": metric,
        "condition": "less_than",
        "target_value": 100,
        "data_source": source,
        "frequency": "daily",
    }


@pytest.fixture
def create(db):
    """Call create_goal as the seeded user, with the LLM returning the given actions.

    The seed already has active strength and nutrition goals whose actions use
    workout_frequency, protein_g and fiber_g.
    """
    user_id = db._test_ids["user_id"]
    db.execute(
        "INSERT INTO user_integrations (user_id, source, is_active) VALUES (%s, 'cronometer', TRUE) "
        "ON CONFLICT DO NOTHING",
        (user_id,),
    )

    def _create(actions=(), domains=("body_composition",), **kwargs):
        with (
            patch.object(goal_tools, "get_request_user_id", return_value=user_id),
            patch.object(goal_tools, "ChatAnthropic") as llm_cls,
        ):
            llm = llm_cls.return_value.with_retry.return_value
            llm.invoke.return_value = AIMessage(content=[
                {"type": "thinking", "thinking": "", "signature": "sig"},
                {"type": "text", "text": json.dumps({"actions": list(actions)})},
            ])
            message = goal_tools.create_goal.invoke(
                {"goal_text": "Reach 15% body fat", "domains": json.dumps(domains), **kwargs}
            )
        saved = [g for g in get_goals_with_actions(user_id) if g["goal_text"] == "Reach 15% body fat"]
        return message, saved, llm_cls

    return _create


def test_monitor_only_saves_goal_without_calling_llm(create):
    message, saved, llm_cls = create(monitor_only=True)
    assert len(saved) == 1
    assert saved[0]["actions"] == []
    assert saved[0]["domains"] == ["body_composition"]
    assert "monitoring goal" in message
    llm_cls.assert_not_called()


def test_all_metrics_conflicting_saves_goal_without_actions(create):
    message, saved, _ = create([_action("protein_g"), _action("fiber_g")])
    assert len(saved) == 1
    assert saved[0]["actions"] == []
    assert "monitoring goal" in message
    assert "fiber_g, protein_g" in message


def test_partial_conflict_keeps_remaining_actions(create):
    message, saved, _ = create([_action("protein_g"), _action("calories")])
    assert [a["metric"] for a in saved[0]["actions"]] == ["calories"]
    assert "Skipped actions for protein_g" in message
    assert "monitoring goal" not in message


@pytest.mark.parametrize("actions", [[], [_action("body_fat_pct")], [_action("calories", "unconnected")]])
def test_no_valid_actions_still_saves_goal(create, actions):
    message, saved, _ = create(actions)
    assert len(saved) == 1
    assert saved[0]["actions"] == []
    assert "monitoring goal" in message


@pytest.mark.parametrize("monitor_only", [True, False])
def test_domain_conflict_still_rejected(create, monitor_only):
    message, saved, _ = create(domains=("strength",), monitor_only=monitor_only)
    assert saved == []
    assert "Domain conflict" in message


@pytest.mark.parametrize("monitor_only", [True, False])
def test_goal_cap_still_enforced(create, monitor_only):
    create(monitor_only=True)  # third active goal
    message, saved, _ = create(domains=("recovery",), monitor_only=monitor_only)
    assert len(saved) == 1
    assert "already have 3 active goals" in message


def test_context_describes_monitoring_goal():
    goal = {
        "title": "Get leaner", "goal_text": "Reach 15% body fat", "status": "active",
        "domains": ["body_composition"], "target_date": None, "actions": [],
    }
    text = "\n".join(_format_goals_lines([goal], {}, datetime.date.today()))
    assert "Domains: body_composition" in text
    assert "Monitoring only (no actions): Reach 15% body fat" in text
