from fastapi import APIRouter, Depends, HTTPException, status

from api.auth import get_current_user_id
from features.account.service import delete_account as delete_user_account

router = APIRouter(prefix="/auth", tags=["auth"])


@router.delete("/account", status_code=204)
def delete_account(user_id: int = Depends(get_current_user_id)) -> None:
    """Permanently delete the authenticated user's account and all their data.

    Removes the local users row (cascading to all data) then deletes the Clerk
    account so the user cannot sign back in with the same identity.
    """
    if not delete_user_account(user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
