"""V2.8D/3: CJdropshipping API V2 authentication and read-only account verification.

Security boundary: the API key, access token, refresh token and raw API
responses are never logged or persisted. Shopify is never contacted here.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

import requests
from requests.adapters import HTTPAdapter

CJ_ORIGIN = "https://developers.cjdropshipping.com"
_AUTH_PATH = "/api2.0/v1/authentication/getAccessToken"
_REFRESH_PATH = "/api2.0/v1/authentication/refreshAccessToken"
_SETTINGS_PATH = "/api2.0/v1/setting/get"
# Query-only POST: CJ shipping method lookup; never an order or fulfillment mutation.
_SHIPPING_METHODS_PATH = "/api2.0/v1/logistic/getAvailableLogistics"
# Catalog endpoint fence: only these three provider GETs are allowed.
_CATALOG_PATHS = {
    "/api2.0/v1/product/listV2": frozenset({"keyWord", "page", "size"}),
    "/api2.0/v1/product/variant/query": frozenset({"pid"}),
    "/api2.0/v1/product/stock/queryByVid": frozenset({"vid"}),
}
_CATALOG_LIST_PATHS = {
    "/api2.0/v1/product/variant/query",
    "/api2.0/v1/product/stock/queryByVid",
}


class CJAuthError(ValueError):
    """Safe, fixed error text. Never include provider request/response contents."""


def _check_secret(secret: str, *, limit: int, label: str) -> str:
    if (not isinstance(secret, str) or not secret or len(secret) > limit or
            secret != secret.strip() or any(not 33 <= ord(char) <= 126 for char in secret)):
        raise CJAuthError(f"{label} is missing or invalid.")
    return secret


def _expiry(value: object, label: str) -> datetime:
    if not isinstance(value, str) or len(value) > 80:
        raise CJAuthError(f"CJ {label} is missing or invalid.")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise CJAuthError(f"CJ {label} is missing or invalid.") from None
    if result.tzinfo is None or result.utcoffset() is None:
        raise CJAuthError(f"CJ {label} must include timezone.")
    return result.astimezone(timezone.utc)


@dataclass(frozen=True, repr=False)
class CJTokens:
    """Secrets deliberately hidden from repr; ephemeral, in-memory only."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    access_expires_at: datetime
    refresh_expires_at: datetime

    def __repr__(self) -> str:
        return "CJTokens(<redacted>)"


@dataclass(frozen=True)
class CJAccountCheck:
    """Non-sensitive subset of CJ settings; no account name/email/ID."""

    authenticated: bool
    sandbox: bool | None
    qps_limit: int | None


class CJAuthClient:
    """Pinned CJ API v2 client with bounded JSON responses and 1.1s pacing.

    One process maintains tokens in RAM. Restarting the CLI requires another
    API-key exchange; CJ documents server-side reuse within a 24-hour window.
    Future persistent encrypted storage requires a separate design decision.
    """

    MAX_RESPONSE_BYTES = 131072

    def __init__(
        self, *, api_key: str,
        session: requests.Session | None = None,
        utc_now: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        min_request_interval: float = 1.1,
    ) -> None:
        self._key = _check_secret(api_key, limit=200, label="CJ_API_KEY")
        if not isinstance(min_request_interval, (int, float)) or not 0 <= min_request_interval <= 10:
            raise CJAuthError("Invalid CJ request pacing configuration.")
        self._owns_session = session is None
        self._session = requests.Session() if self._owns_session else session
        # Injected sessions are trusted test/integration dependencies.
        if self._owns_session:
            self._session.trust_env = False
            self._session.mount("https://", HTTPAdapter(max_retries=0))
        self._utc_now = utc_now or (lambda: datetime.now(timezone.utc))
        self._monotonic = monotonic or time.monotonic
        self._sleep = sleep or time.sleep
        self._min_interval = float(min_request_interval)
        self._last_request_started: float | None = None
        self._tokens: CJTokens | None = None

    def __enter__(self) -> CJAuthClient:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_session:
            self._session.close()
        self._tokens = None

    def _pace(self) -> None:
        now = self._monotonic()
        if self._last_request_started is not None:
            remaining = self._min_interval - (now - self._last_request_started)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_started = self._monotonic()

    def _request(self, method: str, path: str, *, payload: dict | None = None,
                 access_token: str | None = None,
                 params: dict[str, str | int] | None = None) -> dict | list:
        auth_paths = {("POST", _AUTH_PATH), ("POST", _REFRESH_PATH),
                      ("GET", _SETTINGS_PATH)}
        catalog = method == "GET" and path in _CATALOG_PATHS
        shipping = (method == "POST" and path == _SHIPPING_METHODS_PATH)
        if (method, path) not in auth_paths and not catalog and not shipping:
            raise CJAuthError("CJ API endpoint is not allowed.")
        if catalog:
            if (access_token is None or payload is not None or
                    not isinstance(params, dict) or
                    frozenset(params) != _CATALOG_PATHS[path]):
                raise CJAuthError("CJ catalog request was not authorized or validated.")
        elif shipping:
            if (access_token is None or params is not None or
                    not isinstance(payload, dict) or
                    frozenset(payload) != frozenset({"sku", "startCountryCode", "destCountryCode", "platform"}) or
                    payload.get("platform") != "shopify" or
                    not isinstance(payload.get("sku"), str) or
                    not re.fullmatch(r"[A-Za-z0-9_-]{4,100}", payload["sku"]) or
                    any(not isinstance(payload.get(field), str) or
                            not re.fullmatch(r"[A-Z]{2}", payload[field])
                            for field in ("startCountryCode", "destCountryCode"))):
                raise CJAuthError("CJ shipping-method query was not authorized or validated.")
        elif params is not None:
            raise CJAuthError("CJ unexpected query parameters were rejected.")
        headers = {"Accept": "application/json"}
        if method == "POST":
            headers["Content-Type"] = "application/json"
        if access_token is not None:
            headers["CJ-Access-Token"] = _check_secret(
                access_token, limit=1024, label="CJ access token")
        self._pace()
        try:
            request_args = dict(headers=headers, json=payload, timeout=(3.0, 12.0),
                                allow_redirects=False, stream=True, verify=True)
            if params is not None:
                request_args["params"] = params
            with self._session.request(
                method, CJ_ORIGIN + path, **request_args,
            ) as response:
                if response.status_code != 200:
                    raise CJAuthError("CJ HTTP request was rejected (or redirected).")
                ctype = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if ctype != "application/json" and not ctype.endswith("+json"):
                    raise CJAuthError("CJ response content type is not JSON.")
                length = response.headers.get("Content-Length")
                if length is not None:
                    try:
                        reported_length = int(length)
                    except (TypeError, ValueError):
                        raise CJAuthError("CJ Content-Length is malformed.") from None
                    if reported_length < 0:
                        raise CJAuthError("CJ Content-Length is malformed.")
                    if reported_length > self.MAX_RESPONSE_BYTES:
                        raise CJAuthError("CJ response exceeded safe size limit.")
                pieces: list[bytes] = []
                size = 0
                for piece in response.iter_content(chunk_size=16384):
                    size += len(piece)
                    if size > self.MAX_RESPONSE_BYTES:
                        raise CJAuthError("CJ response exceeded safe size limit.")
                    pieces.append(piece)
            body = json.loads(b"".join(pieces).decode("utf-8"))
        except CJAuthError:
            raise
        except (requests.RequestException, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
            raise CJAuthError("CJ network or JSON response validation failed.") from None
        if not isinstance(body, dict):
            raise CJAuthError("CJ returned an unexpected response structure.")
        if body.get("code") != 200 or body.get("result") is not True or body.get("success", True) is not True:
            code = body.get("code")
            # Error code is numeric and safe; never print API-supplied message.
            if type(code) is int and 0 <= code <= 9999999:
                raise CJAuthError(f"CJ API refused request (code {code}).")
            raise CJAuthError("CJ API refused request.")
        data = body.get("data")
        expected = list if path in _CATALOG_LIST_PATHS or path == _SHIPPING_METHODS_PATH else dict
        if not isinstance(data, expected):
            if path not in _CATALOG_PATHS:
                raise CJAuthError("CJ response data object is missing.")
            raise CJAuthError("CJ response data has an unexpected structure.")
        return data

    def catalog_get(self, path: str, params: dict[str, str | int]) -> dict | list:
        """Authenticated catalog-only GET. Not a generic network client.

        Callers must supply parameters through the dedicated CJCatalogService.
        This layer independently fences endpoints, methods, and query keys.
        """
        if path not in _CATALOG_PATHS or frozenset(params) != _CATALOG_PATHS[path]:
            raise CJAuthError("CJ catalog endpoint or query parameters are not allowed.")
        return self._request("GET", path, params=params,
                             access_token=self.get_access_token())

    def shipping_methods_lookup(self, *, sku: str, origin: str, destination: str) -> list:
        """CJ's read-only logistics query. POST is used because CJ specifies it.

        There is no generic POST facility here: no order, payment, or stock write
        endpoint can be reached through this API.
        """
        data = self._request(
            "POST", _SHIPPING_METHODS_PATH,
            payload={"sku": sku, "startCountryCode": origin,
                     "destCountryCode": destination, "platform": "shopify"},
            access_token=self.get_access_token(),
        )
        if not isinstance(data, list):
            raise CJAuthError("CJ shipping-method response has invalid structure.")
        return data

    def _parse_tokens(self, data: dict) -> CJTokens:
        access = _check_secret(data.get("accessToken"), limit=1024, label="CJ access token")
        refresh = _check_secret(data.get("refreshToken"), limit=1024, label="CJ refresh token")
        access_exp = _expiry(data.get("accessTokenExpiryDate"), "access expiry")
        refresh_exp = _expiry(data.get("refreshTokenExpiryDate"), "refresh expiry")
        if min(access_exp, refresh_exp) <= self._utc_now() + timedelta(minutes=5):
            raise CJAuthError("CJ returned expired or near-expiry tokens.")
        return CJTokens(access, refresh, access_exp, refresh_exp)

    def get_access_token(self) -> str:
        margin = self._utc_now() + timedelta(minutes=5)
        if self._tokens is not None and self._tokens.access_expires_at > margin:
            return self._tokens.access_token
        if self._tokens is not None and self._tokens.refresh_expires_at > margin:
            data = self._request("POST", _REFRESH_PATH,
                                 payload={"refreshToken": self._tokens.refresh_token})
        else:
            data = self._request("POST", _AUTH_PATH, payload={"apiKey": self._key})
        self._tokens = self._parse_tokens(data)
        return self._tokens.access_token

    def check_read_only_account(self) -> CJAccountCheck:
        """Auth POST then harmless GET /setting/get; no orders or stock writes."""
        token = self.get_access_token()
        data = self._request("GET", _SETTINGS_PATH, access_token=token)
        if data.get("root") == "NO_PERMISSION":
            raise CJAuthError("CJ account reports insufficient permissions.")
        setting = data.get("setting")
        if not isinstance(setting, dict):
            raise CJAuthError("CJ settings response is incomplete.")
        qps = setting.get("qpsLimit")
        if type(qps) is not int or not 1 <= qps <= 100000:
            qps = None
        sandbox = data.get("isSandbox")
        if type(sandbox) is int and sandbox in (0, 1):
            sandbox = bool(sandbox)
        if type(sandbox) is not bool:
            sandbox = None
        return CJAccountCheck(authenticated=True, sandbox=sandbox, qps_limit=qps)
