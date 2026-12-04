"""Caller authentication for the API.

API Management validates the token at the edge. The API validates it again: the container is reachable
from inside the virtual network, and a service that trusts headers because "the gateway checked" is one
misrouted request away from an incident.

Checks, in order: signature against the tenant's published keys, issuer, audience, expiry, required
scope, then group claims. Tokens whose group list was too large to embed (the "overage" case, signalled
by ``_claim_names``) are rejected rather than treated as "no groups": resolving them needs a Microsoft
Graph call, which this service deliberately has no permission to make.
"""

from __future__ import annotations

import logging
import ssl
from collections.abc import Callable, Mapping
from typing import Any

import certifi
import jwt

from storeops.agent import Caller
from storeops.config import Settings


class AuthError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


KeyResolver = Callable[[str], Any]
_log = logging.getLogger("storeops.auth")


def jwks_key_resolver(tenant_id: str) -> KeyResolver:
    client = jwt.PyJWKClient(
        f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
        cache_keys=True,
        lifespan=3600,
        # An explicit CA bundle: the interpreter's default trust store is not reliable on every platform.
        ssl_context=ssl.create_default_context(cafile=certifi.where()),
    )
    return lambda token: client.get_signing_key_from_jwt(token).key


def caller_from_claims(claims: Mapping[str, Any], settings: Settings) -> Caller:
    scopes = str(claims.get("scp", "")).split()
    if settings.required_scope not in scopes:
        raise AuthError(403, f"token is missing the '{settings.required_scope}' scope")
    if "_claim_names" in claims and "groups" in (claims["_claim_names"] or {}):
        raise AuthError(403, "group claims overage: assign the user fewer groups or use app-assigned groups")
    groups = claims.get("groups") or []
    if not isinstance(groups, list) or not all(isinstance(g, str) for g in groups):
        raise AuthError(403, "token carries no usable group claims")
    known = set(settings.group_ids.values())
    # Keep only groups this application knows about; unrelated memberships are not its business.
    relevant = tuple(sorted(g for g in groups if g in known))
    if not relevant:
        raise AuthError(403, "user is not a member of any StoreOps group")
    user_id = claims.get("oid") or claims.get("sub")
    if not user_id:
        raise AuthError(401, "token has no subject")
    home_store = claims.get("extension_home_store") or None
    return Caller(user_id=str(user_id), group_ids=relevant, home_store=home_store)


def authenticate(authorization: str | None, settings: Settings, resolve_key: KeyResolver) -> Caller:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthError(401, "missing bearer token")
    token = authorization[7:].strip()
    try:
        key = resolve_key(token)
    except jwt.PyJWKClientConnectionError as exc:
        # Our problem, not the caller's: the signing keys could not be fetched.
        _log.error("signing keys unavailable: %s", exc)
        raise AuthError(503, "token validation is temporarily unavailable") from exc
    except jwt.PyJWTError as exc:
        _log.info("token rejected: %s", exc)
        raise AuthError(401, "invalid token") from exc
    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=["RS256"],
            audience=settings.api_audience,
            issuer=f"https://login.microsoftonline.com/{settings.tenant_id}/v2.0",
            options={"require": ["exp", "iss", "aud"]},
        )
    except jwt.PyJWTError as exc:
        # The reason goes to the log, not to the caller.
        _log.info("token rejected: %s", exc)
        raise AuthError(401, "invalid token") from exc
    return caller_from_claims(claims, settings)


def dev_caller(group_header: str | None, store_header: str | None, settings: Settings) -> Caller:
    """Local development only: take audiences from a header. Never enabled in Azure (see ``api.create_app``)."""
    keys = [k.strip() for k in (group_header or "all-staff").split(",") if k.strip()]
    try:
        group_ids = tuple(sorted(settings.group_id_for(k) for k in keys))
    except KeyError as exc:
        raise AuthError(400, str(exc)) from exc
    return Caller(user_id="dev-user", group_ids=group_ids, home_store=store_header)
