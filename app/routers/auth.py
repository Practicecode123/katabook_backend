from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pymongo.database import Database

from app.config import get_settings
from app.database import get_db
from app.schemas.schemas import ChangePasswordRequest, LoginRequest, UserOut
from app.security import (
    COOKIE_NAME,
    create_access_token,
    get_current_user,
    hash_password,
    limiter,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["Auth"])
settings = get_settings()


def _is_https_request(request: Request) -> bool:
    return (
        settings.environment == "production"
        or request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )


@router.post("/login", response_model=UserOut)
@limiter.limit("5/minute")
def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    db: Database = Depends(get_db),
):
    email = payload.email.strip().lower()
    user = db.users.find_one({"email": email}, {"_id": 0})
    if not user or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated. Contact an administrator.",
        )

    token = create_access_token(user["id"], user["role"])
    is_https = _is_https_request(request)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="none" if is_https else "lax",
        secure=is_https,
        max_age=60 * 60 * 12,
        path="/",
    )
    return {**user, "access_token": token}


@router.post("/logout")
def logout(request: Request, response: Response):
    is_https = _is_https_request(request)
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        samesite="none" if is_https else "lax",
        secure=is_https,
    )
    return {"message": "Logged out"}


@router.get("/me", response_model=UserOut)
def get_me(current_user: dict = Depends(get_current_user)):
    return current_user


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    current_user: dict = Depends(get_current_user),
    db: Database = Depends(get_db),
):
    if not verify_password(payload.current_password, current_user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    db.users.update_one(
        {"id": current_user["id"]},
        {"$set": {"password_hash": hash_password(payload.new_password)}},
    )
    return {"message": "Password updated successfully"}
