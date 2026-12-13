"""FastAPI dependency injections for authentication and authorization."""  # pylint: disable=missing-module-docstring

from typing import Optional

from fastapi import HTTPException, status, Request, Depends
from posthog import identify_context
from app.auth.jwt import decode_access_token
from app.auth.csrf import validate_csrf_token


async def get_current_user(request: Request) -> dict:
    """
    Get current user from JWT cookie (required - raises exception if not authenticated)
    Use this for protected endpoints
    """
    token = request.cookies.get("access_token")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        )

    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
        )

    # Attribute everything this request reports (events and errors) to the stable user uuid.
    # The PosthogASGIMiddleware context is already open around the request.
    user_uuid = payload.get("sub")
    if user_uuid:
        identify_context(str(user_uuid))

    return payload


def identify_posthog_user(
    request: Request, user_uuid: str, properties: Optional[dict] = None
) -> None:
    """
    Identify the current request as a user whose identity was only established
    mid-request (login/signup), and set person properties (PII belongs here).
    No-op when PostHog is not configured.
    """
    client = getattr(request.app.state, "posthog", None)
    if client is None:
        return
    try:
        identify_context(str(user_uuid))
        if properties:
            client.set(distinct_id=str(user_uuid), properties=properties)
    except Exception:  # pylint: disable=broad-exception-caught
        pass


def capture_posthog_event(
    request: Request,
    event: str,
    properties: Optional[dict] = None,
    distinct_id: Optional[str] = None,
) -> None:
    """
    Capture a PostHog event from a route handler. Inherits the user identity bound by
    get_current_user / identify_posthog_user; pass distinct_id only when the user is
    known but not identified in this request. Never raises; no-op when PostHog is not configured.
    """
    client = getattr(request.app.state, "posthog", None)
    if client is None:
        return
    try:
        if distinct_id:
            client.capture(event, distinct_id=str(distinct_id), properties=properties)
        else:
            client.capture(event, properties=properties)
    except Exception:  # pylint: disable=broad-exception-caught
        pass


async def require_admin(current_user: dict = Depends(get_current_user)) -> dict:
    """
    Dependency to require admin role
    Use this for admin-only endpoints
    """
    if current_user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required"
        )
    return current_user


async def require_verified_email(
    current_user: dict = Depends(get_current_user),
) -> dict:
    """
    Dependency to require verified email
    Use this for endpoints that need verified users
    """
    if not current_user.get("email_verified", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email address to access this resource",
        )
    return current_user


async def verify_csrf(request: Request = None) -> None:
    """
    Dependency to verify CSRF token
    Use this for state-changing endpoints (POST, PUT, DELETE, PATCH)
    """
    if request:
        await validate_csrf_token(request)
