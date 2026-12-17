"""Authentik OIDC with PKCE, verified identities and revocable server sessions."""
from dataclasses import dataclass
from contextlib import contextmanager
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from urllib.parse import urlencode, urlsplit

import jwt
import requests
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.authorization import AccessError, current_access, permission_for


def auth_enabled():
    return os.getenv("SAFARI_AUTH_ENABLED", "false").lower() == "true"


def safe_return(value):
    return value if isinstance(value, str) and value.startswith("/") and not value.startswith("//") and not any(char in value for char in ("\\", "\r", "\n")) else "/"


@dataclass(repr=False)
class AuthConfig:
    issuer: str
    client_id: str
    client_secret: str
    app_url: str
    session_secret: str
    database: Path
    allow_http: bool = False

    @classmethod
    def from_environment(cls):
        return cls(os.getenv("SAFARI_OIDC_ISSUER_URL", "").rstrip("/") + "/",
            os.getenv("SAFARI_OIDC_CLIENT_ID", ""), os.getenv("SAFARI_OIDC_CLIENT_SECRET", ""),
            os.getenv("SAFARI_APP_URL", "http://127.0.0.1:4320").rstrip("/"), os.getenv("SAFARI_SESSION_SECRET", ""),
            Path(os.getenv("SAFARI_AUTH_SESSION_DB") or Path(__file__).resolve().parents[1] / "state/safari_auth.sqlite3"),
            os.getenv("SAFARI_OIDC_ALLOW_HTTP", "false").lower() == "true")

    @property
    def callback(self): return self.app_url + "/api/auth/callback"

    @property
    def secure_cookie(self): return self.app_url.startswith("https://")

    @property
    def configured(self):
        return bool(self.issuer not in {"", "/"} and self.client_id and self.client_secret and len(self.session_secret) >= 32)


class OidcSessions:
    def __init__(self, config, http=requests, clock=time.time):
        self.config, self.http, self.clock = config, http, clock
        self._metadata = None
        self._keys = None

    @contextmanager
    def _db(self):
        self.config.database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.config.database, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("CREATE TABLE IF NOT EXISTS oauth_state (id TEXT PRIMARY KEY, expires REAL NOT NULL, data TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, expires REAL NOT NULL, identity TEXT NOT NULL, csrf TEXT NOT NULL)")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _digest(self, value): return hashlib.sha256(value.encode()).hexdigest()

    def _signature(self, value):
        return hmac.new(self.config.session_secret.encode(), value.encode(), hashlib.sha256).hexdigest()

    def _cookie_value(self, value): return value + "." + self._signature(value)

    def _cookie_id(self, raw):
        if not raw or not self.config.configured: return None
        value, separator, signature = str(raw).partition(".")
        return value if separator and value.isascii() and signature.isascii() and len(value) < 128 and hmac.compare_digest(self._signature(value), signature) else None

    def _set_cookie(self, response, name, value, seconds):
        response.set_cookie(name, self._cookie_value(value) if value else "", max_age=seconds,
            httponly=True, samesite="lax", secure=self.config.secure_cookie, path="/")

    def _trusted_url(self, value):
        url, issuer = urlsplit(value), urlsplit(self.config.issuer)
        if url.username or url.password or url.scheme not in {"https", "http"} or url.scheme == "http" and not self.config.allow_http:
            raise AccessError("OIDC requires a trusted HTTPS deployment or the explicit existing HTTP deployment setting.", 503, "OIDC_CONFIGURATION_INVALID")
        if (url.scheme, url.netloc) != (issuer.scheme, issuer.netloc):
            raise AccessError("OIDC discovery returned an endpoint outside the configured Authentik origin.", 503, "OIDC_ENDPOINT_INVALID")
        return value

    def discovery(self):
        if not self.config.configured:
            raise AccessError("Safari Authentik login is not configured.", 503, "AUTH_NOT_CONFIGURED")
        if self._metadata is None:
            self._trusted_url(self.config.issuer)
            response = self.http.get(self.config.issuer + ".well-known/openid-configuration", timeout=15)
            response.raise_for_status()
            metadata = response.json()
            if metadata.get("issuer") != self.config.issuer:
                raise AccessError("OIDC discovery issuer does not match the configured issuer.", 503, "OIDC_ISSUER_INVALID")
            for key in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri"):
                self._trusted_url(metadata.get(key, ""))
            self._metadata = metadata
        return self._metadata

    def login(self, request):
        if not self.config.configured:
            raise AccessError("Safari Authentik login is not configured.", 503, "AUTH_NOT_CONFIGURED")
        # Establish the login cookie on the callback host, including when an
        # operator opens localhost instead of the canonical 127.0.0.1 address.
        if request.headers.get("host") != urlsplit(self.config.app_url).netloc:
            return RedirectResponse(self.config.app_url + "/api/auth/login?" + urlencode({"returnTo": safe_return(request.query_params.get("returnTo"))}), status_code=303)
        metadata = self.discovery()
        login_id, state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(4))
        data = {"state": state, "nonce": nonce, "verifier": verifier, "returnTo": safe_return(request.query_params.get("returnTo"))}
        with self._db() as db:
            db.execute("DELETE FROM oauth_state WHERE expires < ?", (self.clock(),))
            db.execute("INSERT INTO oauth_state VALUES (?,?,?)", (self._digest(login_id), self.clock() + 600, json.dumps(data)))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        response = RedirectResponse(metadata["authorization_endpoint"] + "?" + urlencode({
            "client_id": self.config.client_id, "redirect_uri": self.config.callback, "response_type": "code",
            "scope": "openid email profile", "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"}), status_code=303)
        self._set_cookie(response, "safari_login", login_id, 600)
        response.headers["Cache-Control"] = "no-store"
        return response

    def validate_token(self, token, nonce, metadata):
        if jwt.get_unverified_header(token).get("alg") != "RS256":
            raise AccessError("Unsupported identity-token signature.", 401, "OIDC_TOKEN_INVALID")
        if self._keys is None:
            self._keys = jwt.PyJWKClient(metadata["jwks_uri"], timeout=15)
        signing_key = self._keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(token, signing_key.key, algorithms=["RS256"], audience=self.config.client_id,
            issuer=self.config.issuer, leeway=30, options={"require": ["iss", "sub", "aud", "exp", "iat", "nonce"]})
        if not hmac.compare_digest(str(claims.get("nonce")), nonce) or not isinstance(claims.get("sub"), str) or not claims["sub"]:
            raise AccessError("Identity-token nonce or subject does not match this login.", 401, "OIDC_TOKEN_INVALID")
        audience = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
        if (len(audience) > 1 or "azp" in claims) and claims.get("azp") != self.config.client_id:
            raise AccessError("Identity token was issued to another client.", 401, "OIDC_TOKEN_INVALID")
        return claims

    def callback(self, request):
        login_id = self._cookie_id(request.cookies.get("safari_login"))
        if not login_id:
            raise AccessError("The sign-in cookie is missing. Start sign-in again.", 401, "OIDC_STATE_INVALID")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM oauth_state WHERE id=?", (self._digest(login_id),)).fetchone()
            db.execute("DELETE FROM oauth_state WHERE id=?", (self._digest(login_id),))
        data = json.loads(row["data"]) if row else {}
        state = request.query_params.get("state", "")
        code = request.query_params.get("code", "")
        if not row or row["expires"] < self.clock() or not state.isascii() or not hmac.compare_digest(data.get("state", ""), state) or not code:
            raise AccessError("Sign-in expired or its state did not match. Start sign-in again.", 401, "OIDC_STATE_INVALID")
        metadata = self.discovery()
        response = self.http.post(metadata["token_endpoint"], auth=(self.config.client_id, self.config.client_secret), data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": self.config.callback, "code_verifier": data["verifier"]}, timeout=15)
        response.raise_for_status()
        tokens = response.json()
        claims = self.validate_token(tokens.get("id_token", ""), data["nonce"], metadata)
        profile_response = self.http.get(metadata["userinfo_endpoint"], headers={"Authorization": "Bearer " + tokens["access_token"]}, timeout=15)
        profile_response.raise_for_status()
        profile = profile_response.json()
        email = str(profile.get("email") or claims.get("email") or "").strip().lower()
        if profile.get("sub") != claims["sub"] or profile.get("email") and claims.get("email") and str(claims["email"]).strip().lower() != email:
            raise AccessError("Authentik identity and profile do not match.", 401, "OIDC_PROFILE_INVALID")
        identity = {"issuer": claims["iss"], "sub": claims["sub"], "email": email,
            "name": profile.get("name") or profile.get("preferred_username") or claims["sub"],
            "username": profile.get("preferred_username") or claims.get("preferred_username") or claims["sub"]}
        session_id, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE expires < ?", (self.clock(),))
            db.execute("INSERT INTO sessions VALUES (?,?,?,?)", (self._digest(session_id), self.clock() + 8*3600, json.dumps(identity), csrf))
        response = RedirectResponse(self.config.app_url + data["returnTo"], status_code=303)
        self._set_cookie(response, "safari_login", "", 0)
        self._set_cookie(response, "safari_session", session_id, 8*3600)
        response.headers["Cache-Control"] = "no-store"
        return response

    def current(self, request):
        session_id = self._cookie_id(request.cookies.get("safari_session"))
        if not session_id: return None
        with self._db() as db:
            row = db.execute("SELECT * FROM sessions WHERE id=? AND expires>?", (self._digest(session_id), self.clock())).fetchone()
        return {"identity": json.loads(row["identity"]), "csrf": row["csrf"]} if row else None

    def check_csrf(self, request, session):
        if request.headers.get("sec-fetch-site") == "cross-site" or request.headers.get("origin") not in (None, self.config.app_url):
            raise AccessError("Cross-site app mutation rejected.", 403, "CSRF_INVALID")
        supplied = request.headers.get("x-csrf-token", "")
        if not session or not supplied.isascii() or not hmac.compare_digest(session["csrf"], supplied):
            raise AccessError("Refresh the authenticated app before making changes.", 403, "CSRF_INVALID")

    def logout(self, request):
        session = self.current(request)
        self.check_csrf(request, session)
        session_id = self._cookie_id(request.cookies.get("safari_session"))
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE id=?", (self._digest(session_id),))
        response = JSONResponse({"signedOut": True})
        self._set_cookie(response, "safari_session", "", 0)
        return response


class AuthenticationMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, sessions, authorization):
        super().__init__(app)
        self.sessions_factory, self.authorization_factory = sessions, authorization

    async def dispatch(self, request, call_next):
        path = request.url.path
        public = path == "/api/health" or path.startswith("/api/auth/")
        if not auth_enabled() or not path.startswith("/api/") or public or request.method == "OPTIONS":
            result = await call_next(request)
            if path.startswith("/api/auth/"):
                result.headers["Cache-Control"] = "no-store"
            return result
        try:
            sessions = self.sessions_factory()
            if not sessions.config.configured:
                raise AccessError("Safari Authentik login is not configured.", 503, "AUTH_NOT_CONFIGURED")
            session = await run_in_threadpool(sessions.current, request)
            if not session: raise AccessError("Sign in with Authentik.", 401, "AUTHENTICATION_REQUIRED")
            authorization = await run_in_threadpool(self.authorization_factory)
            access = await run_in_threadpool(authorization.resolve, session["identity"])
            required = permission_for(request.method, path)
            if not required or required not in access["permissions"]:
                raise AccessError("Your current Team permissions do not allow this action.")
            if request.method not in {"GET", "HEAD"}:
                sessions.check_csrf(request, session)
            request.state.safari_access = access
        except AccessError as exc:
            return JSONResponse({"detail": {"code": exc.code, "message": str(exc)}}, status_code=exc.status)
        except Exception:
            return JSONResponse({"detail": {"code": "ACCESS_STORE_UNAVAILABLE", "message": "Authentication or Grist permissions are unavailable. No unauthenticated fallback is used."}}, status_code=503)
        token = current_access.set(access)
        try:
            result = await call_next(request)
            result.headers["Cache-Control"] = "no-store"
            return result
        finally:
            current_access.reset(token)
