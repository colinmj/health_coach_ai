"""Goal reads and writes for the /goals API. analytics/goals.py stays read-only."""

from analytics.goals import get_goals_with_actions
from db.connection import get_connection


def get_goal(user_id: int, goal_id: int) -> dict | None:
    """One active goal with its actions, or None if it isn't the user's (or isn't active)."""
    return next((g for g in get_goals_with_actions(user_id) if g["id"] == goal_id), None)


def delete_goal(user_id: int, goal_id: int) -> bool:
    """Delete a goal with its actions and their compliance rows. False if not the user's goal."""
    with get_connection() as conn:
        goal = conn.execute(
            "SELECT id FROM goals WHERE id = %s AND user_id = %s",
            (goal_id, user_id),
        ).fetchone()
        if not goal:
            return False

        conn.execute(
            "DELETE FROM action_compliance WHERE action_id IN (SELECT id FROM actions WHERE goal_id = %s)",
            (goal_id,),
        )
        conn.execute("DELETE FROM actions WHERE goal_id = %s", (goal_id,))
        conn.execute("DELETE FROM goals WHERE id = %s AND user_id = %s", (goal_id, user_id))
    return True
