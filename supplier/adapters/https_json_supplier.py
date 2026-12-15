"""V2.8D/2 — bounded, authenticated HTTPS supplier JSON adapter.

No Shopify credentials, mutations, or persistent feed files are handled here.
Use only against an independently verified supplier-owned HTTPS endpoint.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter

from supplier.adapters.json_file_supplier import JsonFileSupplierAdapter, SupplierFeedError
from supplier.models import SupplierProduct


class HttpsSupplierError(ValueError):
    """Public safe reason; do not include HTTP bodies, URLs, or tokens."""


@dataclass(frozen=True)
class HttpsSupplierSnapshot:
    supplier_host: str
    products: tuple[SupplierProduct, ...]
    content_sha256: str
    bytes_received: int


class HttpsJsonSupplierAdapter:
    """Fetch normalized JSON arrays from one explicitly pinned HTTPS host.

    Security: TLS verification, bearer token env injected by caller, no redirects,
    bounded body, short timeouts, host validation. This is transport trust, not
    confirmation that supplier quantities should override Shopify sales.
    """

    MAX_BYTES = 2_000_000
    MAX_ROWS = 5_000

    def __init__(
        self,
        *,
        endpoint: str,
        expected_host: str,
        bearer_token: str,
        session: requests.Session | None = None,
    ) -> None:
        host = self._validate_endpoint(endpoint, expected_host)
        if not isinstance(bearer_token, str) or not bearer_token.strip():
            raise HttpsSupplierError("Supplier bearer token is missing.")
        if len(bearer_token) > 4096 or any(not 33 <= ord(char) <= 126 for char in bearer_token):
            raise HttpsSupplierError("Supplier bearer token is invalid.")
        self._endpoint = endpoint
        self._host = host
        self._token = bearer_token
        self._session = session

    @staticmethod
    def _validate_endpoint(endpoint: str, expected_host: str) -> str:
        if not isinstance(endpoint, str) or not isinstance(expected_host, str):
            raise HttpsSupplierError("Supplier HTTPS endpoint and host must be strings.")
        if not endpoint or endpoint != endpoint.strip() or any(not 33 <= ord(c) <= 126 or c == "\\" for c in endpoint):
            raise HttpsSupplierError("Supplier HTTPS endpoint format is invalid.")
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        if len(expected_host) > 253 or not re.fullmatch(rf"{label}(?:\.{label})+", expected_host):
            raise HttpsSupplierError("Supplier host must be a lowercase DNS hostname.")
        if expected_host.startswith("localhost.") or expected_host.endswith((".local", ".internal", ".localhost")):
            raise HttpsSupplierError("Local supplier endpoints are not accepted.")
        try:
            ipaddress.ip_address(expected_host)
        except ValueError:
            pass
        else:
            raise HttpsSupplierError("Supplier endpoint cannot be an IP address.")
        try:
            parts = urlsplit(endpoint)
            port = parts.port
        except ValueError:
            raise HttpsSupplierError("Supplier endpoint has invalid URL or port.") from None
        if (parts.scheme != "https" or parts.hostname != expected_host or
                parts.username is not None or parts.password is not None or
                port not in (None, 443) or parts.fragment or parts.query):
            raise HttpsSupplierError("Supplier URL violates pinned HTTPS endpoint policy.")
        return expected_host

    def fetch(self) -> HttpsSupplierSnapshot:
        session = requests.Session() if self._session is None else self._session
        if self._session is None:
            session.trust_env = False
            session.mount("https://", HTTPAdapter(max_retries=0))
        # No caller-visible exception body or URL: some providers embed secrets.
        try:
            with session.get(
                self._endpoint,
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Accept": "application/json",
                    "Cache-Control": "no-cache",
                },
                timeout=(3.0, 12.0),
                allow_redirects=False,
                stream=True,
                verify=True,
            ) as response:
                if response.status_code != 200:
                    raise HttpsSupplierError("Supplier endpoint did not return HTTP 200.")
                ctype = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if ctype != "application/json" and not ctype.endswith("+json"):
                    raise HttpsSupplierError("Supplier response is not JSON.")
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_content(chunk_size=65536):
                    total += len(chunk)
                    if total > self.MAX_BYTES:
                        raise HttpsSupplierError("Supplier response exceeds maximum size.")
                    chunks.append(chunk)
                raw = b"".join(chunks)
        except HttpsSupplierError:
            raise
        except requests.RequestException:
            raise HttpsSupplierError("Supplier HTTPS transport failed.") from None
        finally:
            if self._session is None:
                session.close()
        try:
            rows = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HttpsSupplierError("Supplier returned malformed UTF-8 JSON.") from None
        if not isinstance(rows, list) or len(rows) > self.MAX_ROWS:
            raise HttpsSupplierError("Supplier response must be a bounded JSON array.")
        try:
            products = JsonFileSupplierAdapter.normalize_rows(rows)
        except SupplierFeedError:
            raise HttpsSupplierError("Supplier response failed SKU and row validation.") from None
        return HttpsSupplierSnapshot(
            supplier_host=self._host,
            products=products,
            content_sha256=hashlib.sha256(raw).hexdigest(),
            bytes_received=len(raw),
        )
