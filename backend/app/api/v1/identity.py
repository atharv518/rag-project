"""HTTP boundaries for personal identity and the limited public preview."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_db
from app.core.config import Settings
from app.core.errors import AppError, AuthorizationError
from app.db.models import User
from app.schemas.identity import (
    Credentials,
    GuestStatus,
    PreviewAnswer,
    PreviewRequest,
    Profile,
    Registration,
)
from app.services import guest, identity

ACCESS = "nova_access"
REFRESH = "nova_refresh"
GUEST = "nova_guest"
DB = Annotated[AsyncSession, Depends(get_db)]
Config = Annotated[Settings, Depends(get_app_settings)]


class BodyTooLarge(AppError):
    status_code = 413
    error_code = "BODY_TOO_LARGE"


class BrowserRoute(APIRoute):
    """Reject untrusted browser mutations and bound JSON before parsing."""

    stream_upload = False

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            config = get_app_settings(request)
            if request.method == "POST" and (
                request.headers.get("origin") not in config.APP_CORS_ORIGINS
                or request.headers.get("x-nova-client") != "web"
            ):
                raise AuthorizationError("Untrusted browser request.")
            if request.method == "POST" and not self.stream_upload:
                data = bytearray()
                async for chunk in request.stream():
                    if len(data) + len(chunk) > 16384:
                        raise BodyTooLarge("Request exceeds 16 KiB.")
                    data.extend(chunk)

                original_receive = request.receive
                replayed = False

                async def receive():
                    nonlocal replayed
                    if replayed:
                        return await original_receive()
                    replayed = True
                    return {"type": "http.request", "body": bytes(data), "more_body": False}

                request = Request(request.scope, receive)
            response = await handler(request)
            response.headers["Cache-Control"] = "no-store"
            return response

        return guarded


async def limit_requests(request: Request, db: DB, config: Config) -> str:
    peer = request.client.host if request.client else "unknown"
    network = guest.network_key(config, peer)
    # Failed credential attempts should never exhaust a browser's logout budget.
    scope = "public" if "/public/" in request.url.path else request.scope["route"].name
    await guest.throttle(db, config, network, scope)
    return network


Network = Annotated[str, Depends(limit_requests)]
router = APIRouter(
    route_class=BrowserRoute, tags=["Identity"], dependencies=[Depends(limit_requests)]
)


def cookie(response: Response, config: Settings, key: str, value: str, max_age: int) -> None:
    response.set_cookie(
        key,
        value,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=config.APP_ENV in {"production", "staging"},
        path="/api/v1/auth" if key == REFRESH else "/api/v1/public" if key == GUEST else "/api/v1",
    )


def set_session(response: Response, config: Settings, tokens: identity.Tokens) -> None:
    cookie(response, config, ACCESS, tokens.access, tokens.access_seconds)
    cookie(response, config, REFRESH, tokens.refresh, tokens.refresh_seconds)


async def get_current_user(request: Request, db: DB) -> User:
    return await identity.active_user(db, request.cookies.get(ACCESS, ""))


@router.post("/auth/register", status_code=202)
async def register(form: Registration, db: DB) -> dict[str, str]:
    await identity.register(db, form)
    return {"message": "If this address is available, your account is ready. Please sign in."}


@router.post("/auth/login", response_model=Profile)
async def login(form: Credentials, db: DB, config: Config, response: Response) -> User:
    user, tokens = await identity.login(db, config, form)
    set_session(response, config, tokens)
    return user


@router.get("/users/me", response_model=Profile)
async def profile(user: Annotated[User, Depends(get_current_user)]) -> User:
    return user


@router.post("/auth/refresh", status_code=204)
async def refresh(request: Request, response: Response, db: DB, config: Config) -> None:
    tokens = await identity.renew(db, config, request.cookies.get(REFRESH, ""))
    set_session(response, config, tokens)


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, response: Response, db: DB, config: Config) -> None:
    await identity.logout(db, request.cookies.get(ACCESS, ""), request.cookies.get(REFRESH, ""))
    cookie(response, config, ACCESS, "", 0)
    cookie(response, config, REFRESH, "", 0)


@router.post("/public/session")
async def guest_session(
    request: Request, response: Response, db: DB, config: Config, network: Network
) -> GuestStatus:
    state, token = await guest.open_guest(db, config, network, request.cookies.get(GUEST, ""))
    cookie(response, config, GUEST, token, 86400)
    return state


@router.post("/public/preview")
async def preview(
    request: Request, form: PreviewRequest, db: DB, config: Config, network: Network
) -> PreviewAnswer:
    return await guest.preview(db, config, network, request.cookies.get(GUEST, ""), form)
