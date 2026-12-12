from fastapi import APIRouter, Depends, HTTPException, status, Response, Query, Body, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool
from typing import List
import asyncpg
from datetime import timedelta
from uuid import UUID
import structlog
import asyncio
from app.kafka.producer import kafka_producer

from app.database.connection import get_db_read, get_db_write
from app.database.transactions import DB
from app.schemas.users import (
    UserSignup, UserResponse, UserLogin, UserLogout, LoginResponse, AdminUserResponse
)
from app.auth.jwt import verify_password, create_access_token
from app.auth.csrf import generate_csrf_token
from app.auth.dependencies import (
    get_current_user, verify_csrf, require_admin, identify_posthog_user,
    capture_posthog_event
)
from app.services.email_service import email_service
from app.templates.email_verification import (
    verification_success_page,
    verification_error_page,
    verification_server_error_page
)
from app.redis.rate_limit import rate_limit
from app.config import settings

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/users", tags=["users"])


@router.post("/signup", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def signup(
    user_data: UserSignup,
    request: Request,
    db: asyncpg.Connection = Depends(get_db_write),
):
    try:
        user = await DB.create_user(
            conn=db,
            name=user_data.name,
            email=user_data.email,
            password=user_data.password,
        )

        try:
            await email_service.send_verification_email(
                to_email=user.email,
                token=user.verification_token,
                user_name=user.name,
            )
        except Exception as email_error:
            logger.error("email_send_error", error=str(email_error))
            await DB.delete_user_by_uuid(conn=db, user_uuid=user.uuid)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to send verification email, user deleted",
            )

        identify_posthog_user(
            request,
            str(user.uuid),
            {"email": user.email, "name": user.name},
        )
        capture_posthog_event(request, "user_signed_up")

        return user

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except Exception as e:
        logger.error("signup_error", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred during signup",
        )


@router.get("/verify-email/{token}", response_class=HTMLResponse)
async def verify_email(
    token: str,
    request: Request,
    db: asyncpg.Connection = Depends(get_db_write),
):
    """Verify user email with token from email link - returns HTML page"""
    try:
        user = await DB.verify_email(conn=db, token=token)
        capture_posthog_event(request, "email_verified", distinct_id=str(user.uuid))
        return verification_success_page(user.email)
    except ValueError as e:
        return verification_error_page(str(e))
    except Exception as e:
        logger.error("email_verification_error", error=str(e))
        return verification_server_error_page()


@router.post("/resend-verification")
async def resend_verification(
    email: str,
    request: Request,
    db: asyncpg.Connection = Depends(get_db_write),
    _: None = Depends(
                rate_limit(
                    route_name="resend_verification",
                    ip_limit=2,
                    global_limit=10,
                )
            )
):
    """Resend verification email"""
    try:
        user = await DB.resend_verification_email(conn=db, email=email)
        verification_token = user.verification_token

        if verification_token:
            await email_service.send_verification_email(
                to_email=user.email,
                token=verification_token,
                user_name=user.name
            )
            capture_posthog_event(
                request, "verification_email_resent", distinct_id=str(user.uuid)
            )

        return {"message": "Verification email sent. Please check your inbox."}

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error("resend_verification_error", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to resend verification email"
        )


@router.post("/login", response_model=LoginResponse)
async def login(
    user_data: UserLogin,
    request: Request,
    response: Response,
    # Uses write pool intentionally: guards against replication lag
    # immediately after signup
    db: asyncpg.Connection = Depends(get_db_write)
):
    user = await DB.get_user_by_email(conn=db, email=user_data.email)

    # BLOCKING: bcrypt at 12 rounds is ~300ms of CPU. Run on the event
    # loop it stalled EVERY concurrent request, not just logins.
    # bcrypt 5.x is Rust and releases the GIL, so on a worker thread the
    # main thread runs in true parallel. See backend/CONCURRENCY.md.
    if not user or not await run_in_threadpool(
        verify_password,
        user_data.password,
        user.hashed_password,
    ):
        logger.warning("login_failed", email=user_data.email, reason="invalid_credentials")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password"
        )

    jwt_payload = {
        "sub": str(user.uuid),
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "email_verified": user.email_verified,
        "created_at": user.created_at.isoformat()
    }

    access_token_expires = timedelta(minutes=settings.access_token_expire_minutes)
    access_token = create_access_token(data=jwt_payload, expires_delta=access_token_expires)
    csrf_token = generate_csrf_token()

    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=not settings.debug,
        samesite="lax",
        max_age=int(access_token_expires.total_seconds())
    )
    response.set_cookie(
        key="csrf_token",
        value=csrf_token,
        httponly=False,
        secure=not settings.debug,
        samesite="lax",
        max_age=int(access_token_expires.total_seconds())
    )

    identify_posthog_user(
        request,
        str(user.uuid),
        {
            "email": user.email,
            "name": user.name,
            "role": user.role,
            "email_verified": user.email_verified,
        },
    )

    capture_posthog_event(
        request,
        "user_logged_in",
        {"email_verified": user.email_verified, "role": user.role, "lang": user_data.lang},
    )

    logger.info("login_success", user_uuid=str(user.uuid), email_verified=user.email_verified)

    asyncio.create_task(kafka_producer.publish_event(
        topic="user-logins",
        key=user_data.lang,
        payload={
            "user_uuid": str(user.uuid),
            "email": user.email,
            "lang": user_data.lang,
        },
    ))

    return LoginResponse(
        message="Login successful",
        csrf_token=csrf_token,
        user={
            "email": user.email,
            "email_verified": user.email_verified
        }
    )


@router.post("/logout")
async def logout(
    response: Response,
    user_data: UserLogout,
):
    response.delete_cookie(key="access_token", httponly=True, secure=not settings.debug, samesite="lax")
    response.delete_cookie(key="csrf_token", httponly=False, secure=not settings.debug, samesite="lax")

    asyncio.create_task(kafka_producer.publish_event(
        topic="user-logouts",
        key=user_data.lang,
        payload={"lang": user_data.lang},
    ))

    logger.info("logout_success")
    return {"message": "Logout successful"}


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(current_user: dict = Depends(get_current_user)):
    logger.info("get_current_user", user_uuid=current_user.get("sub"))
    return UserResponse(
        uuid=current_user["sub"],
        name=current_user["name"],
        email=current_user["email"],
        role=current_user.get("role", "user"),
        email_verified=current_user.get("email_verified", False),
        created_at=current_user["created_at"]
    )


@router.delete("/me", status_code=status.HTTP_200_OK)
async def delete_me(
    request: Request,
    response: Response,
    current_user: dict = Depends(get_current_user),
    db: asyncpg.Connection = Depends(get_db_write),
    _: None = Depends(verify_csrf)
):
    user_uuid = current_user["sub"]

    try:
        result = await DB.delete_user_by_uuid(conn=db, user_uuid=UUID(user_uuid))

        response.delete_cookie(key="access_token", httponly=True, secure=not settings.debug, samesite="lax")
        response.delete_cookie(key="csrf_token", httponly=False, secure=not settings.debug, samesite="lax")

        capture_posthog_event(
            request,
            "user_account_deleted",
            {"company_deleted": bool(result.company_deleted)},
        )

        logger.info(
            "user_account_deleted_with_companies",
            user_uuid=user_uuid,
            email=current_user["email"],
            company_deleted=result.company_deleted
        )

        return {
            "message": "User account and all associated data successfully deleted",
            "company_deleted": result.company_deleted
        }

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error("user_deletion_error", user_uuid=user_uuid, error=str(e), exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete user account"
        )


@router.get("/admin/all-users", response_model=List[AdminUserResponse])
async def get_all_users(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(require_admin),
    db: asyncpg.Connection = Depends(get_db_read)
):
    try:
        users = await DB.get_all_users_admin(conn=db, limit=limit, offset=offset)
        logger.info("admin_get_all_users", admin_email=current_user["email"], users_count=len(users))
        return users
    except HTTPException:
        raise
    except Exception as e:
        logger.error("get_all_users_error", error=str(e), exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve users"
        )


@router.delete("/admin/users/{user_uuid}", status_code=status.HTTP_200_OK)
async def admin_delete_user(
    user_uuid: UUID,
    current_user: dict = Depends(require_admin),
    db: asyncpg.Connection = Depends(get_db_write),
    _: None = Depends(verify_csrf)
):
    try:
        if str(user_uuid) == current_user["sub"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot delete your own admin account. Use /users/me endpoint instead."
            )

        result = await DB.admin_delete_user_by_uuid(
            conn=db,
            user_uuid=user_uuid
        )

        logger.info(
            "admin_deleted_user_successfully",
            deleted_user_uuid=str(user_uuid),
            deleted_user_email=result.email,
            company_deleted=result.company_deleted,
            admin_email=current_user["email"]
        )

        return {
            "message": "User and all associated companies successfully deleted",
            "user_uuid": result.user_uuid,
            "email": result.email,
            "company_deleted": result.company_deleted
        }

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error("admin_delete_user_error", user_uuid=str(user_uuid), error=str(e), exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete user"
        )