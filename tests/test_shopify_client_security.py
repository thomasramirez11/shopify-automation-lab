"""Offline security regression cases: only synthetic credentials and responses."""
import traceback
from unittest.mock import Mock

import pytest
import requests

from shopify.client import ShopifyClient


@pytest.fixture
def client(monkeypatch):
    # Prevent accidental network requests even if a regression bypasses the mock.
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network request")
    monkeypatch.setattr(requests.sessions.Session, "send", forbidden)
    instance = ShopifyClient("test-store.myshopify.com", "fake-id", "fake-secret", "2026-07")
    instance.session.post = Mock()
    return instance


def response(body=None, status=200):
    result = Mock(status_code=status)
    result.json.return_value = body
    return result


def test_transport_defaults(client):
    assert client.session.trust_env is False
    assert client.session.get_adapter("https://test-store.myshopify.com").max_retries.total == 0


@pytest.mark.parametrize("domain", [
    "https://test-store.myshopify.com", "test-store.myshopify.com/path",
    "test-store.myshopify.com.evil.invalid", "evil.invalid", "127.0.0.1",
    "test-store.myshopify.com:443", "test-store.myshopify.com@evil.invalid",
    "test-store.myshopify.com?x=1", "test-store.myshopify.com#x",
    "test-store.myshopify.com\n", "-store.myshopify.com", "a"*64+".myshopify.com", None,
])
def test_invalid_domain_blocked_before_session_creation(domain, monkeypatch):
    factory = Mock(side_effect=AssertionError("session created"))
    monkeypatch.setattr(requests, "Session", factory)
    with pytest.raises(ValueError, match="store domain"):
        ShopifyClient(domain, "fake-id", "fake-secret", "2026-07")
    factory.assert_not_called()


@pytest.mark.parametrize("version", ["unstable", "2026-13", "2026/07", "2026-07/other", None])
def test_invalid_version_blocked(version):
    with pytest.raises(ValueError, match="API version"):
        ShopifyClient("test-store.myshopify.com", "fake-id", "fake-secret", version)


def test_modified_destination_is_revalidated(client):
    client.store_domain = "unexpected.invalid"
    with pytest.raises(ValueError, match="store domain"):
        client.graphql("query { shop { id } }")
    client.session.post.assert_not_called()


def test_valid_authentication_and_graphql(client):
    payload = {"shop": {"id": "gid://shopify/Shop/1"}}
    client.session.post.side_effect = [response({"access_token": "fake-token", "expires_in": 123}), response({"data": payload})]
    assert client.graphql("query { shop { id } }") == payload
    assert client.token_expires_in == 123
    assert client.session.post.call_count == 2
    auth, query = client.session.post.call_args_list
    assert auth.args == ("https://test-store.myshopify.com/admin/oauth/access_token",)
    assert auth.kwargs["data"]["client_secret"] == "fake-secret"
    assert query.args == ("https://test-store.myshopify.com/admin/api/2026-07/graphql.json",)
    assert query.kwargs["headers"]["X-Shopify-Access-Token"] == "fake-token"
    for call in (auth, query):
        assert call.kwargs["allow_redirects"] is False
        assert call.kwargs["verify"] is True
        assert call.kwargs["timeout"] == 15


@pytest.mark.parametrize("phase", ["auth", "graphql"])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308, 429, 500])
def test_non_200_never_parsed_or_retried(client, phase, status):
    reply = response({"secret": "FAKE-SENSITIVE"}, status)
    client.session.post.return_value = reply
    if phase == "graphql":
        client.access_token = "fake-token"
    with pytest.raises(ConnectionError):
        client.authenticate() if phase == "auth" else client.graphql("mutation { example }")
    client.session.post.assert_called_once()
    assert client.session.post.call_args.kwargs["allow_redirects"] is False
    reply.json.assert_not_called()


@pytest.mark.parametrize("phase", ["auth", "graphql"])
def test_network_error_has_no_raw_exception_in_traceback(client, phase):
    client.session.post.side_effect = requests.ConnectionError("FAKE-SENSITIVE")
    if phase == "graphql":
        client.access_token = "fake-token"
    with pytest.raises(ConnectionError) as captured:
        client.authenticate() if phase == "auth" else client.graphql("query { example }")
    assert "FAKE-SENSITIVE" not in "".join(traceback.format_exception(captured.value))
    client.session.post.assert_called_once()


@pytest.mark.parametrize("token", [None, "", "bad token", "bad\r\nheader", 123, "é", "x"*4097])
def test_invalid_access_token_rejected(client, token):
    client.session.post.return_value = response({"access_token": token})
    with pytest.raises(RuntimeError, match="access token"):
        client.authenticate()
    assert client.access_token is None


def test_graphql_invalid_existing_token_no_request(client):
    client.access_token = "bad\nheader"
    with pytest.raises(RuntimeError, match="access token"):
        client.graphql("query { example }")
    client.session.post.assert_not_called()


def test_graphql_errors_sanitized(client):
    client.access_token = "fake-token"
    client.session.post.return_value = response({"errors": [{"message": "FAKE-SENSITIVE"}], "data": {}})
    with pytest.raises(RuntimeError, match="GraphQL returned errors") as captured:
        client.graphql("query { example }")
    assert "FAKE-SENSITIVE" not in str(captured.value)


@pytest.mark.parametrize("body", [None, [], {"data": None}, {"data": []}, {}])
def test_malformed_graphql_envelope(client, body):
    client.access_token = "fake-token"
    client.session.post.return_value = response(body)
    with pytest.raises(RuntimeError):
        client.graphql("query { example }")


def test_invalid_json_error_sanitized(client):
    client.access_token = "fake-token"
    reply = response()
    reply.json.side_effect = ValueError("FAKE-SENSITIVE")
    client.session.post.return_value = reply
    with pytest.raises(RuntimeError) as captured:
        client.graphql("query { example }")
    assert "FAKE-SENSITIVE" not in "".join(traceback.format_exception(captured.value))


def test_mutation_user_errors_preserved_for_receipt_classifier(client):
    client.access_token = "fake-token"
    data = {"inventorySetQuantities": {"userErrors": [{"message": "conflict"}]}}
    client.session.post.return_value = response({"data": data})
    assert client.graphql("mutation { example }", {"id": "synthetic"}) == data
    assert client.session.post.call_args.kwargs["json"]["variables"] == {"id": "synthetic"}
