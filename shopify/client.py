"""Shopify Admin API transport for the trusted, single-store laboratory."""

import re

import requests
from requests.adapters import HTTPAdapter


class ShopifyClient:
    """Authenticate and exchange GraphQL messages over a restricted transport.

    Business authorization belongs to the calling workflow; this client is
    not itself a read-only query fence or an inventory execution gate.
    """

    def __init__(self, store_domain: str, client_id: str, client_secret: str,
                 api_version: str):
        self.store_domain = store_domain
        self.client_id = client_id
        self.client_secret = client_secret
        self.api_version = api_version
        self.access_token = None
        self.token_expires_in = None
        self._validate_destination()

        # Do not inherit proxies, netrc credentials or CA overrides from the
        # environment. Never automatically retry a mutation or follow redirects.
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.mount("https://", HTTPAdapter(max_retries=0))

    def _validate_destination(self) -> None:
        """Accept only a canonical myshopify.com hostname and version path."""
        if not isinstance(self.store_domain, str) or not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com",
            self.store_domain,
        ):
            raise ValueError("Shopify store domain must be a canonical myshopify.com hostname.")
        if not isinstance(self.api_version, str) or not re.fullmatch(
            r"[0-9]{4}-(?:0[1-9]|1[0-2])", self.api_version
        ):
            raise ValueError("Shopify API version must use YYYY-MM format.")

    @staticmethod
    def _valid_token(token: object) -> bool:
        # Access tokens are opaque. Reject control characters, whitespace and
        # non-ASCII bytes before placing any value in an HTTP header.
        return isinstance(token, str) and 0 < len(token) <= 4096 and all(
            33 <= ord(char) <= 126 for char in token
        )

    def _post_json(self, url: str, *, failure_message: str, **kwargs) -> dict:
        """One HTTPS POST; never propagate provider text or request exceptions."""
        try:
            response = self.session.post(
                url, timeout=15, allow_redirects=False, verify=True, **kwargs
            )
        except requests.RequestException:
            raise ConnectionError(failure_message) from None

        if response.status_code != 200:
            # raise_for_status() alone does not reject redirects.
            raise ConnectionError(failure_message)
        try:
            data = response.json()
        except (ValueError, UnicodeError):
            raise RuntimeError("Shopify returned an invalid JSON response.") from None
        if not isinstance(data, dict):
            raise RuntimeError("Shopify returned an unexpected response structure.")
        return data

    def authenticate(self) -> None:
        """Exchange app credentials for a temporary access token."""
        self._validate_destination()
        data = self._post_json(
            f"https://{self.store_domain}/admin/oauth/access_token",
            failure_message="Could not authenticate with Shopify.",
            data={"grant_type": "client_credentials", "client_id": self.client_id,
                  "client_secret": self.client_secret},
            headers={"Accept": "application/json"},
        )
        token = data.get("access_token")
        if not self._valid_token(token):
            raise RuntimeError("Shopify returned a missing or invalid access token.")
        self.access_token = token
        self.token_expires_in = data.get("expires_in")

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        """Send a GraphQL operation without exposing raw provider diagnostics."""
        self._validate_destination()
        if not self.access_token:
            self.authenticate()
        if not self._valid_token(self.access_token):
            raise RuntimeError("Shopify access token is invalid.")

        data = self._post_json(
            f"https://{self.store_domain}/admin/api/{self.api_version}/graphql.json",
            failure_message="Could not communicate with Shopify's GraphQL API.",
            json={"query": query, "variables": variables or {}},
            headers={"Content-Type": "application/json",
                     "X-Shopify-Access-Token": self.access_token},
        )
        if data.get("errors"):
            raise RuntimeError("Shopify GraphQL returned errors.")
        result = data.get("data")
        if not isinstance(result, dict):
            raise RuntimeError("Shopify GraphQL data object is missing or invalid.")
        # Preserve mutation userErrors inside data for existing receipt policies.
        return result
