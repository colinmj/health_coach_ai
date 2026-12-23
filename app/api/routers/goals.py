from fastapi import APIRouter, Depends, HTTPException, Response

from analytics.goals import get_goals_with_actions
from api.auth import get_current_user_id
from features.goals import service as goal_service

router = APIRouter(prefix="/goals", tags=["goals"])


@router.get("/")
def list_goals(user_id: int = Depends(get_current_user_id)) -> list[dict]:
    return get_goals_with_actions(user_id)


@router.get("/{goal_id}")
def get_goal(goal_id: int, user_id: int = Depends(get_current_user_id)) -> dict:
    goal = goal_service.get_goal(user_id, goal_id)
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    return goal


@router.delete("/{goal_id}", status_code=204)
def delete_goal(goal_id: int, user_id: int = Depends(get_current_user_id)) -> Response:
    if not goal_service.delete_goal(user_id, goal_id):
        raise HTTPException(status_code=404, detail="Goal not found")
    return Response(status_code=204)
