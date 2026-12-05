"""CJ adapter contract and safety tests, with no network or real credentials."""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import requests

from supplier.adapters.cj_auth import CJAuthClient, CJAuthError, CJ_ORIGIN
from scripts.cj_auth_readonly import main

NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
KEY = 'TEST-CJ-API-KEY-DO-NOT-USE'
ACCESS = 'FAKE-CJ-ACCESS-TOKEN-DO-NOT-USE'
REFRESH = 'FAKE-CJ-REFRESH-TOKEN-DO-NOT-USE'


def token_reply(*, access: str = ACCESS, refresh: str = REFRESH, minutes: int = 60):
    expires = (NOW + timedelta(minutes=minutes)).isoformat()
    return {'code': 200, 'result': True, 'success': True, 'data': {
        'accessToken': access, 'refreshToken': refresh,
        'accessTokenExpiryDate': expires,
        'refreshTokenExpiryDate': (NOW + timedelta(hours=3)).isoformat(),
    }}


def settings_reply():
    return {'code': 200, 'result': True, 'data': {
        'openEmail': 'private@example.invalid', 'openId': 999,
        'root': 'GENERAL', 'isSandbox': False, 'setting': {'qpsLimit': 1},
    }}


class FakeResponse:
    def __init__(self, body=None, *, status=200, content_type='application/json', raw=None,
                 length=None):
        self.raw = json.dumps(body).encode() if raw is None else raw
        self.status_code = status
        self.headers = {'Content-Type': content_type}
        if length is not None:
            self.headers['Content-Length'] = str(length)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_content(self, chunk_size):
        for start in range(0, len(self.raw), 16384):
            yield self.raw[start:start+16384]


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if not self.responses:
            raise AssertionError('Unexpected network request')
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def client(session, **opts):
    return CJAuthClient(api_key=KEY, session=session, utc_now=lambda: NOW,
                        min_request_interval=0, **opts)


def test_01_token_post_uses_official_pinned_host_and_api_key_in_json():
    fake = FakeSession([FakeResponse(token_reply())])
    assert client(fake).get_access_token() == ACCESS
    method, url, kw = fake.calls[0]
    assert method == 'POST' and url == CJ_ORIGIN + '/api2.0/v1/authentication/getAccessToken'
    assert kw['json'] == {'apiKey': KEY}
    assert kw['allow_redirects'] is False and kw['verify'] is True
    assert kw['timeout'] == (3.0, 12.0) and kw['stream'] is True


def test_02_settings_uses_access_header_without_api_key():
    fake = FakeSession([FakeResponse(token_reply()), FakeResponse(settings_reply())])
    result = client(fake).check_read_only_account()
    assert result.authenticated and not result.sandbox and result.qps_limit == 1
    method, url, kw = fake.calls[-1]
    assert method == 'GET' and url.endswith('/api2.0/v1/setting/get')
    assert kw['headers']['CJ-Access-Token'] == ACCESS
    assert 'Authorization' not in kw['headers']
    assert KEY not in str(kw)


def test_03_tokens_reused_in_memory_without_extra_network():
    fake = FakeSession([FakeResponse(token_reply())])
    c = client(fake)
    assert c.get_access_token() == c.get_access_token() == ACCESS
    assert len(fake.calls) == 1


def test_04_near_expiry_refreshes_instead_of_exposing_api_key():
    fake = FakeSession([FakeResponse(token_reply(minutes=6)),
                        FakeResponse(token_reply(access='NEW-TOKEN', minutes=120))])
    c = client(fake)
    assert c.get_access_token() == ACCESS
    c._utc_now = lambda: NOW + timedelta(minutes=2)
    assert c.get_access_token() == 'NEW-TOKEN'
    assert fake.calls[1][1].endswith('/authentication/refreshAccessToken')
    assert fake.calls[1][2]['json'] == {'refreshToken': REFRESH}


def test_05_invalid_key_is_rejected():
    for invalid in (None, '', ' abc', 'abc\n', 'abc\x7f', 'x'*201):
        with pytest.raises(CJAuthError):
            CJAuthClient(api_key=invalid)


def test_06_non_200_rejected():
    with pytest.raises(CJAuthError, match='HTTP'):
        client(FakeSession([FakeResponse(status=401)])).get_access_token()


def test_07_redirect_rejected():
    with pytest.raises(CJAuthError, match='HTTP'):
        client(FakeSession([FakeResponse(status=302)])).get_access_token()


def test_08_non_json_rejected():
    with pytest.raises(CJAuthError, match='content type'):
        client(FakeSession([FakeResponse(content_type='text/html')])).get_access_token()


def test_09_invalid_json_rejected():
    with pytest.raises(CJAuthError, match='validation'):
        client(FakeSession([FakeResponse(raw=b'{bad')])).get_access_token()


def test_10_oversized_response_rejected():
    with pytest.raises(CJAuthError, match='size'):
        client(FakeSession([FakeResponse(raw=b'x'*131073)])).get_access_token()


def test_11_large_content_length_rejected_early():
    with pytest.raises(CJAuthError, match='size'):
        client(FakeSession([FakeResponse(length=500000)])).get_access_token()


def test_12_invalid_content_length_rejected():
    with pytest.raises(CJAuthError, match='Content-Length'):
        client(FakeSession([FakeResponse(length='not-number')])).get_access_token()


def test_13_http_transport_error_redacted():
    with pytest.raises(CJAuthError) as exc:
        client(FakeSession([requests.ConnectionError('SECRET-key in exception')])).get_access_token()
    assert 'SECRET' not in str(exc.value)


def test_14_api_error_does_not_echo_message():
    body = {'code': 1601000, 'result': False, 'message': 'KEY_SHOULD_NOT_LEAK', 'data': None}
    with pytest.raises(CJAuthError) as exc:
        client(FakeSession([FakeResponse(body)])).get_access_token()
    assert '1601000' in str(exc.value) and 'LEAK' not in str(exc.value)


def test_15_missing_response_data_rejected():
    with pytest.raises(CJAuthError, match='data object'):
        client(FakeSession([FakeResponse({'code':200, 'result':True, 'data':None})])).get_access_token()


def test_16_missing_token_rejected():
    reply = token_reply(); del reply['data']['refreshToken']
    with pytest.raises(CJAuthError):
        client(FakeSession([FakeResponse(reply)])).get_access_token()


def test_17_timezone_naive_expiry_rejected():
    reply = token_reply(); reply['data']['accessTokenExpiryDate'] = '2027-01-01T00:00:00'
    with pytest.raises(CJAuthError, match='timezone'):
        client(FakeSession([FakeResponse(reply)])).get_access_token()


def test_18_expired_token_rejected():
    with pytest.raises(CJAuthError, match='expired'):
        client(FakeSession([FakeResponse(token_reply(minutes=-1))])).get_access_token()


def test_19_tokens_repr_redacted():
    fake = FakeSession([FakeResponse(token_reply())]); c = client(fake)
    c.get_access_token()
    shown = repr(c._tokens)
    assert 'redacted' in shown and ACCESS not in shown and REFRESH not in shown


def test_20_no_permission_account_rejected():
    s = settings_reply(); s['data']['root'] = 'NO_PERMISSION'
    with pytest.raises(CJAuthError, match='permissions'):
        client(FakeSession([FakeResponse(token_reply()), FakeResponse(s)])).check_read_only_account()


def test_21_incomplete_settings_rejected():
    s = settings_reply(); s['data']['setting'] = None
    with pytest.raises(CJAuthError, match='incomplete'):
        client(FakeSession([FakeResponse(token_reply()), FakeResponse(s)])).check_read_only_account()


def test_22_pacing_applies_to_consecutive_calls():
    times = [100.0]
    sleeps = []
    def tick():
        return times[0]
    def sleep(duration):
        sleeps.append(duration); times[0] += duration
    fake = FakeSession([FakeResponse(token_reply()), FakeResponse(settings_reply())])
    with CJAuthClient(api_key=KEY, session=fake, utc_now=lambda: NOW,
                      monotonic=tick, sleep=sleep, min_request_interval=1.1) as c:
        c.check_read_only_account()
    assert sleeps == [pytest.approx(1.1)]


def test_23_cli_defaults_to_offline_no_secret_read(monkeypatch):
    monkeypatch.delenv('CJ_API_KEY', raising=False)
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        assert main([]) == 0
    assert 'NOT RUN' in buffer.getvalue()


def test_24_cli_success_redacts_tokens_and_personal_info(monkeypatch):
    monkeypatch.setenv('CJ_API_KEY', KEY)
    fake = FakeSession([FakeResponse(token_reply()), FakeResponse(settings_reply())])
    original = CJAuthClient
    class FixedClient(original):
        def __init__(self, *, api_key):
            super().__init__(api_key=api_key, session=fake, utc_now=lambda: NOW, min_request_interval=0)
    with patch('scripts.cj_auth_readonly.CJAuthClient', FixedClient):
        output = io.StringIO()
        with redirect_stdout(output):
            assert main(['--check']) == 0
    result = output.getvalue()
    assert 'CJ_AUTHENTICATED_READ_ONLY' in result
    for secret in (KEY, ACCESS, REFRESH, 'private@example.invalid', '999'):
        assert secret not in result


def test_25_cli_bad_key_reports_only_safe_reason(monkeypatch):
    monkeypatch.setenv('CJ_API_KEY', 'BAD KEY WITH SPACES')
    output = io.StringIO()
    with redirect_stdout(output):
        assert main(['--check']) == 2
    assert 'BAD KEY' not in output.getvalue()


def test_26_invalid_response_top_level_array_rejected():
    with pytest.raises(CJAuthError):
        client(FakeSession([FakeResponse([1,2,3])])).get_access_token()


def test_27_missing_result_flag_rejected():
    r = token_reply(); del r['result']
    with pytest.raises(CJAuthError):
        client(FakeSession([FakeResponse(r)])).get_access_token()


def test_28_unknown_sandbox_and_qps_do_not_leak_account():
    r = settings_reply(); r['data']['isSandbox'] = 'unknown'; r['data']['setting']['qpsLimit'] = 'secret'
    result = client(FakeSession([FakeResponse(token_reply()), FakeResponse(r)])).check_read_only_account()
    assert result.sandbox is None and result.qps_limit is None


def test_29_token_cache_cleared_when_closed():
    fake = FakeSession([FakeResponse(token_reply())]); c = client(fake)
    c.get_access_token(); c.close()
    assert c._tokens is None


def test_30_no_shopify_mutation_or_order_path_possible():
    c = client(FakeSession([]))
    with pytest.raises(CJAuthError, match='not allowed'):
        c._request('POST','/api2.0/v1/shopping/order/createOrder')
