"""Offline supplier transport hardening tests; never use real provider credentials."""
import pytest
import requests
from unittest.mock import Mock

from supplier.adapters.cj_auth import CJAuthClient, CJAuthError
from supplier.adapters.https_json_supplier import HttpsJsonSupplierAdapter, HttpsSupplierError

HOST = 'inventory.vendor-example.com'


def feed(**kwargs):
    return HttpsJsonSupplierAdapter(endpoint=f'https://{HOST}/v1/inventory',
                                    expected_host=HOST, bearer_token='TEST_ONLY', **kwargs)


def test_owned_cj_session_ignores_environment_and_retries(monkeypatch):
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example.invalid:8080')
    with CJAuthClient(api_key='TEST_ONLY') as client:
        assert client._session.trust_env is False
        assert client._session.get_adapter('https://').max_retries.total == 0


def test_owned_https_session_is_hardened_and_closed(monkeypatch):
    session = requests.Session()
    response = Mock(status_code=200, headers={'Content-Type': 'application/json'})
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.iter_content.return_value = [b'[]']
    session.get = Mock(return_value=response)
    session.close = Mock()
    monkeypatch.setattr(requests, 'Session', lambda: session)
    assert feed().fetch().products == ()
    assert session.trust_env is False
    assert session.get_adapter('https://').max_retries.total == 0
    assert session.get.call_count == 1
    assert session.get.call_args.kwargs['verify'] is True
    assert session.get.call_args.kwargs['allow_redirects'] is False
    session.close.assert_called_once()


@pytest.mark.parametrize('secret', ['bad token', 'é', '\x7f', '\u0085', 'x'*201])
def test_cj_invalid_keys_rejected(secret):
    with pytest.raises(CJAuthError):
        CJAuthClient(api_key=secret)


@pytest.mark.parametrize('token', ['bad token', 'é', '\x7f', '\u0085', 'x'*4097])
def test_feed_invalid_tokens_rejected(token):
    with pytest.raises(HttpsSupplierError):
        HttpsJsonSupplierAdapter(endpoint=f'https://{HOST}/v1/inventory',
                                 expected_host=HOST, bearer_token=token)


@pytest.mark.parametrize('host', ['-bad.example.com', 'bad-.example.com', 'a'*64+'.example.com'])
def test_invalid_dns_labels_rejected(host):
    with pytest.raises(HttpsSupplierError):
        HttpsJsonSupplierAdapter(endpoint=f'https://{host}/data',
                                 expected_host=host, bearer_token='TEST_ONLY')


@pytest.mark.parametrize('url', [f'https://{HOST}/bad\\path', f'https://{HOST}/é', 'https://[bad'])
def test_invalid_url_rejected(url):
    with pytest.raises(HttpsSupplierError):
        HttpsJsonSupplierAdapter(endpoint=url, expected_host=HOST, bearer_token='TEST_ONLY')


def test_injected_cj_session_is_not_reconfigured_or_closed():
    session = Mock()
    client = CJAuthClient(api_key='TEST_ONLY', session=session)
    assert client._session is session
    client.close()
    session.mount.assert_not_called()
    session.close.assert_not_called()
