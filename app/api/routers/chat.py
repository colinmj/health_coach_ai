import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.auth import get_current_user_id
from api.deps import check_budget_dependency
from agent import sessions
from agent.runner import astream_run

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


class ChatRequest(BaseModel):
    query: str
    session_id: int | None = None
    confirmed: bool = False  # True when user has acknowledged re-run of an expensive tool


@router.post("/stream")
async def chat_stream(
    request: ChatRequest,
    user_id: int = Depends(get_current_user_id),
    _budget: dict = Depends(check_budget_dependency),
) -> StreamingResponse:
    # Checked before streaming starts: once the 200 + event-stream headers are sent
    # we can no longer return a 404. astream_run checks ownership again itself.
    if request.session_id is not None and not await run_in_threadpool(
        sessions.session_belongs_to, user_id, request.session_id
    ):
        raise HTTPException(status_code=404, detail="Session not found")

    async def generate():
        try:
            async for event in astream_run(
                request.query,
                request.session_id,
                user_id,
                confirmed=request.confirmed,
            ):
                yield f"data: {json.dumps(event)}\n\n"
        except Exception as e:
            logger.exception("Chat stream error")
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")
