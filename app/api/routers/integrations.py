from fastapi import APIRouter, Depends
from pydantic import BaseModel

from api.auth import get_current_user_id
from integrations import credentials
from integrations.catalog import CATALOGUE

router = APIRouter(prefix="/integrations", tags=["integrations"])


@router.get("/available")
def available_integrations() -> list[dict]:
    return CATALOGUE


class ActivateRequest(BaseModel):
    sources: list[str]
    credentials: dict[str, str] = {}


@router.post("/", status_code=201)
def create_integrations(
    body: ActivateRequest,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    return {"created": credentials.activate_integrations(user_id, body.sources, body.credentials)}


class DataImportRequest(BaseModel):
    assignments: dict[str, str]


@router.post("/data-imports", status_code=201)
def save_data_imports(
    body: DataImportRequest,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    return {"saved": credentials.save_data_imports(user_id, body.assignments)}


@router.get("/data-imports")
def get_data_imports(user_id: int = Depends(get_current_user_id)) -> dict:
    return credentials.get_data_imports(user_id)


@router.delete("/{source}", status_code=204)
def delete_integration(
    source: str,
    user_id: int = Depends(get_current_user_id),
) -> None:
    credentials.delete_integration(user_id, source)
