"""One identity boundary for pages, jobs, API requests and file downloads."""

import os
import time
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
import requests
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.middleware.sessions import SessionMiddleware


@dataclass(frozen=True)
class Identity:
    issuer: str
    subject: str
    admin: bool = False
    auditor: bool = False
    groups: tuple[str, ...] = ()

    @property
    def local(self):
        return self.issuer == "local"


def setting(name):
    value = os.getenv("LAZYBIDS_" + name)
    if not value:
        raise RuntimeError(f"Missing LAZYBIDS_{name}")
    return value


@lru_cache(maxsize=4)
def signing_keys(issuer):
    response = requests.get(issuer + "/.well-known/openid-configuration", timeout=10)
    response.raise_for_status()
    doc = response.json()
    if doc["issuer"] != issuer or urlsplit(doc["jwks_uri"]).scheme != urlsplit(issuer).scheme:
        raise HTTPException(503, "Invalid identity provider configuration")
    return jwt.PyJWKClient(doc["jwks_uri"], timeout=10)


def groups(claims):
    values = claims.get("groups", [])
    if not isinstance(values, list) or not all(isinstance(g, str) for g in values):
        return ()
    return tuple(values)


def bearer_identity(token, issuer, audience):
    try:
        key = signing_keys(issuer).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=audience,
            options={"require": ["exp", "sub", "iat"]},
        )
        return claims["sub"], groups(claims)
    except (jwt.PyJWTError, ValueError) as exc:
        raise HTTPException(401, "Invalid access token") from exc
    except requests.RequestException as exc:
        raise HTTPException(503, "Identity provider unavailable") from exc


def identify(request: Request):
    issuer = request.app.state.issuer
    if not issuer:
        if not request.client or request.client.host not in ("127.0.0.1", "::1"):
            raise HTTPException(403, "Local mode requires loopback")
        if request.url.hostname not in ("127.0.0.1", "::1", "localhost"):
            raise HTTPException(403, "Invalid local host")
        return Identity("local", "operator", True, True)

    authorization = request.headers.get("authorization")
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401)
        subject, teams = bearer_identity(token, issuer, request.app.state.audience)
    else:
        if (
            request.session.get("issuer") != issuer
            or not request.session.get("sub")
            or request.session.get("until", 0) <= time.time()
        ):
            raise HTTPException(401, "Sign in required")
        subject = request.session["sub"]
        teams = groups(request.session)
    return Identity(
        issuer,
        subject,
        subject in os.getenv("LAZYBIDS_ADMINS", "").split(),
        subject in os.getenv("LAZYBIDS_AUDITORS", "").split(),
        teams,
    )


def configure(app):
    mode = os.getenv("LAZYBIDS_MODE", "local")
    if mode not in ("local", "oidc"):
        raise RuntimeError("LAZYBIDS_MODE must be local or oidc")
    if mode == "local" and os.getenv("LAZYBIDS_ISSUER"):
        raise RuntimeError("Set LAZYBIDS_MODE=oidc when configuring an issuer")
    app.state.issuer = None
    if mode == "local":
        return
    issuer = setting("ISSUER").rstrip("/")
    origin = setting("ORIGIN").rstrip("/")
    for url in (issuer, origin):
        parsed = urlsplit(url)
        if (
            not parsed.hostname
            or parsed.username
            or parsed.query
            or parsed.fragment
            or not (
                parsed.scheme == "https"
                or (parsed.scheme == "http" and parsed.hostname == "127.0.0.1")
            )
        ):
            raise RuntimeError("HTTPS required outside the loopback demo")
    secret = setting("SESSION_SECRET")
    if len(secret) < 32:
        raise RuntimeError("Use a random session secret of at least 32 characters")
    app.state.issuer = issuer
    app.state.origin = origin
    app.state.audience = setting("AUDIENCE")
    if app.state.audience == setting("CLIENT_ID"):
        raise RuntimeError("Use a distinct API audience")
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        session_cookie="lb_session",
        max_age=1800,
        same_site="lax",
        https_only=origin.startswith("https"),
    )
    provider = OAuth().register(
        "institution",
        client_id=setting("CLIENT_ID"),
        client_secret=setting("CLIENT_SECRET"),
        server_metadata_url=issuer + "/.well-known/openid-configuration",
        client_kwargs={"scope": "openid", "code_challenge_method": "S256"},
    )

    @app.get("/login", include_in_schema=False)
    async def login(request: Request):
        request.session.clear()
        return await provider.authorize_redirect(request, origin + "/callback")

    @app.get("/callback", include_in_schema=False)
    async def callback(request: Request):
        try:
            token = await provider.authorize_access_token(request)
        except OAuthError as exc:
            raise HTTPException(401, "Sign-in failed") from exc
        claims = token["userinfo"]
        if claims["iss"] != issuer:
            raise HTTPException(401)
        request.session.clear()
        request.session.update(
            issuer=issuer,
            sub=claims["sub"],
            groups=groups(claims),
            until=min(claims["exp"], int(time.time()) + 1800),
        )
        return RedirectResponse("/", 303)

    @app.post("/logout", include_in_schema=False)
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/signed-out", 303)

    @app.get("/signed-out", include_in_schema=False)
    def signed_out():
        return {"message": "Signed out of LazyBIDS"}
