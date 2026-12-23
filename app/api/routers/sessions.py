from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from agent import sessions as session_service
from api.auth import get_current_user_id

router = APIRouter(prefix="/sessions", tags=["sessions"])


@router.get("/")
def list_sessions(user_id: int = Depends(get_current_user_id)) -> list[dict]:
    return session_service.list_sessions(user_id)


class UpdateSessionBody(BaseModel):
    title: Optional[str] = None
    pinned: Optional[bool] = None


@router.patch("/{session_id}")
def update_session(
    session_id: int,
    body: UpdateSessionBody,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    try:
        row = session_service.update_session(user_id, session_id, body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return row


@router.delete("/{session_id}")
def delete_session(
    session_id: int,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    if not session_service.delete_session(user_id, session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"deleted": True}


@router.get("/{session_id}/messages")
def get_session_messages(session_id: int, user_id: int = Depends(get_current_user_id)) -> list[dict]:
    messages = session_service.get_session_messages(user_id, session_id)
    if messages is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return messages
