import json
import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, field_validator

from agent import sessions
from agent.tools._config import build_source_map
from api.auth import get_current_user_id
from db.context import set_current_user_id
from agent.subagents.workout_builder import agent as workout_builder_agent
from agent.subagents.workout_builder import service as builder_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workout-builder", tags=["workout-builder"])


# ---------------------------------------------------------------------------
# Streaming chat
# ---------------------------------------------------------------------------

class WorkoutBuilderRequest(BaseModel):
    query: str
    session_id: int | None = None


@router.post("/stream")
async def workout_builder_stream(
    request: WorkoutBuilderRequest,
    user_id: int = Depends(get_current_user_id),
) -> StreamingResponse:
    # Security first: session ownership checked before feature gate so we don't
    # leak which sessions exist by returning 400 instead of 404.
    if request.session_id is not None and not await run_in_threadpool(
        sessions.session_belongs_to, user_id, request.session_id
    ):
        raise HTTPException(status_code=404, detail="Session not found")

    source_map = await run_in_threadpool(build_source_map, user_id)
    if source_map.get("strength") != "hevy":
        raise HTTPException(status_code=400, detail="Connect Hevy to use the workout builder")

    async def generate():
        try:
            async for event in workout_builder_agent.astream_run(
                request.query,
                request.session_id,
                user_id,
            ):
                yield f"data: {json.dumps(event)}\n\n"
        except Exception as e:
            logger.exception("Workout builder stream error")
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# Programs
# ---------------------------------------------------------------------------

@router.get("/programs")
def list_programs(user_id: int = Depends(get_current_user_id)) -> list[dict]:
    """List all training programs for the user (metadata only, no full blocks JSONB)."""
    return builder_service.list_programs(user_id)


@router.get("/programs/{program_id}")
def get_program(
    program_id: str,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Return a single program with its full blocks JSONB."""
    program = builder_service.get_program(user_id, program_id)
    if not program:
        raise HTTPException(status_code=404, detail="Program not found")
    return program


@router.delete("/programs/{program_id}", status_code=204)
def delete_program(
    program_id: str,
    user_id: int = Depends(get_current_user_id),
) -> None:
    if not builder_service.delete_program(user_id, program_id):
        raise HTTPException(status_code=404, detail="Program not found")


class SyncSessionRequest(BaseModel):
    block_index: int
    session_index: int


@router.post("/programs/{program_id}/sync-session")
def sync_session_to_hevy_endpoint(
    program_id: str,
    body: SyncSessionRequest,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Push a single session from a program to Hevy as one routine."""
    try:
        return builder_service.sync_session_to_hevy(user_id, program_id, body.block_index, body.session_index)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/programs/{program_id}/sync-to-hevy")
def sync_program_to_hevy_endpoint(
    program_id: str,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Push a program's routines to Hevy. Only valid for programs with type='hevy'."""
    set_current_user_id(user_id)
    try:
        return builder_service.sync_program_to_hevy(user_id, program_id)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# Training blocks
# ---------------------------------------------------------------------------

class CreateBlockRequest(BaseModel):
    name: str
    goal: str
    start_date: str
    end_date: str | None = None
    notes: str | None = None

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def validate_date(cls, v: str | None) -> str | None:
        if v is None:
            return v
        try:
            date.fromisoformat(v)
        except ValueError:
            raise ValueError(f"Date must be in YYYY-MM-DD format, got: {v!r}")
        return v


class UpdateBlockRequest(BaseModel):
    name: str | None = None
    goal: str | None = None
    end_date: str | None = None
    notes: str | None = None

    @field_validator("end_date", mode="before")
    @classmethod
    def validate_end_date(cls, v: str | None) -> str | None:
        if v is None:
            return v
        try:
            date.fromisoformat(v)
        except ValueError:
            raise ValueError(f"end_date must be in YYYY-MM-DD format, got: {v!r}")
        return v


@router.get("/blocks")
def list_blocks(user_id: int = Depends(get_current_user_id)) -> list[dict]:
    """List all training blocks for the user, newest first."""
    return builder_service.list_blocks(user_id)


@router.post("/blocks")
def create_block(
    body: CreateBlockRequest,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Create a new training block. Closes any currently open block first."""
    start = date.fromisoformat(body.start_date)
    end = date.fromisoformat(body.end_date) if body.end_date else None
    return builder_service.create_training_block(user_id, body.name, body.goal, start, end, body.notes)


@router.patch("/blocks/{block_id}")
def update_block(
    block_id: int,
    body: UpdateBlockRequest,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Update fields on an existing training block."""
    updates = body.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    block = builder_service.update_block(user_id, block_id, updates)
    if not block:
        raise HTTPException(status_code=404, detail="Block not found")
    return block


@router.get("/blocks/{block_id}/performance")
def get_block_performance_endpoint(
    block_id: int,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Return training performance data for a specific block (date-range query)."""
    result = builder_service.get_block_with_performance(user_id, block_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Block not found")
    return result
