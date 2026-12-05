"""V2.8D/2: no real supplier calls, no real Shopify calls, no disk secrets."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
import requests

from supplier.adapters.https_json_supplier import HttpsJsonSupplierAdapter, HttpsSupplierError
from supplier.adapters.json_file_supplier import JsonFileSupplierAdapter
from supplier.comparison.models import ShopifyVariantState
from supplier.comparison.snapshot import ShopifyComparisonSnapshot
from supplier.lifecycle.feed_to_plan import (
    FeedGateStatus, FeedPlanError, build_supplier_feed_dry_run,
    build_supplier_products_dry_run,
)
from scripts.supplier_https_feed_to_plan_readonly import main as cli_main

NOW = datetime(2026, 11, 26, 18, 0, tzinfo=timezone.utc)
HOST = 'inventory.vendor-example.com'
URL = f'https://{HOST}/v1/inventory'


def rows(now=NOW):
    stamp = now.isoformat()
    return [
        dict(sku='SUP-CAP-001', name='Cap', available=25, cost='4.25',
             currency='USD', updated_at=stamp),
        dict(sku='SUP-SHIRT-L', name='Shirt', available=40, cost='3.00',
             currency='USD', updated_at=stamp),
    ]


class FakeResponse:
    def __init__(self, data, *, status=200, content_type='application/json', chunk_size=65536):
        self.data = data
        self.status_code = status
        self.headers = {'Content-Type': content_type}
        self.chunk_size = chunk_size
        self.entered = False
    def __enter__(self):
        self.entered = True
        return self
    def __exit__(self, *args):
        return False
    def iter_content(self, chunk_size):
        for index in range(0, len(self.data), self.chunk_size):
            yield self.data[index:index+self.chunk_size]


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.response


def source(data=None, *, response=None, error=None):
    binary = json.dumps(rows() if data is None else data).encode('utf-8')
    fake = FakeResponse(binary) if response is None else response
    session = FakeSession(fake, error)
    adapter = HttpsJsonSupplierAdapter(
        endpoint=URL, expected_host=HOST,
        bearer_token='TOP_SECRET_TEST_TOKEN', session=session)
    return adapter, session, binary


def mappings(tmp_path):
    path = tmp_path/'mapping.json'
    path.write_text(json.dumps([
        dict(supplier_code='demo_supplier', supplier_sku='SUP-CAP-001',
             shopify_variant_id='gid://shopify/ProductVariant/111',
             shopify_sku='AUTO-Cap-001', active=True),
        dict(supplier_code='demo_supplier', supplier_sku='SUP-SHIRT-L',
             shopify_variant_id='gid://shopify/ProductVariant/222',
             shopify_sku='AUTO-shirt-L', active=True),
    ]), encoding='utf-8')
    return path


def reader(variant_id):
    sku, quantity, cost = (
        ('AUTO-Cap-001', 26, '4.25') if variant_id.endswith('/111')
        else ('AUTO-shirt-L', 42, '3.00'))
    return ShopifyComparisonSnapshot(
        ShopifyVariantState(variant_id, sku, quantity),
        Decimal(cost), 'USD', 'TEST')


def test_https_fetch_preserves_bytes_and_never_emits_secret():
    adapter, session, raw = source()
    snapshot = adapter.fetch()
    assert len(snapshot.products) == 2
    assert snapshot.content_sha256 == hashlib.sha256(raw).hexdigest()
    assert snapshot.bytes_received == len(raw)
    assert snapshot.supplier_host == HOST
    assert session.calls[0][0] == URL
    kwargs = session.calls[0][1]
    assert kwargs['headers']['Authorization'] == 'Bearer TOP_SECRET_TEST_TOKEN'
    assert kwargs['allow_redirects'] is False and kwargs['stream'] is True
    assert kwargs['verify'] is True
    assert kwargs['timeout'] == (3.0, 12.0)


def test_https_and_local_parsers_share_the_same_contract(tmp_path):
    adapter, _, raw = source()
    path = tmp_path/'supplier.json'
    path.write_bytes(raw)
    assert JsonFileSupplierAdapter(path).list_products() == adapter.fetch().products


def test_https_products_feed_into_existing_plan(tmp_path):
    adapter, _, raw = source()
    snapshot = adapter.fetch()
    kwargs = dict(
        mapping_path=mappings(tmp_path), supplier_code='demo_supplier',
        snapshot_reader=reader, now=NOW,
    )
    remote = build_supplier_products_dry_run(
        products=snapshot.products, feed_digest=snapshot.content_sha256, **kwargs)
    feed = tmp_path/'feed.json'
    feed.write_bytes(raw)
    local = build_supplier_feed_dry_run(feed_path=feed, **kwargs)
    assert remote.status is FeedGateStatus.UNVERIFIED_OWNERSHIP
    assert remote.feed_digest == local.feed_digest
    assert remote.plan.fingerprint == local.plan.fingerprint
    assert remote.manifest.manifest_fingerprint == local.manifest.manifest_fingerprint
    assert [(x.current_inventory_quantity, x.proposed_inventory_quantity)
            for x in remote.plan.items] == [(26,25),(42,40)]
    assert remote.execution_authorized is False
    assert remote.live_shopify_writes == remote.project_sqlite_writes == 0


@pytest.mark.parametrize('bad_url,bad_host', [
    ('http://inventory.vendor-example.com/data', HOST),
    ('https://other.example.com/data', HOST),
    ('https://u:p@inventory.vendor-example.com/data', HOST),
    ('https://inventory.vendor-example.com:444/data', HOST),
    ('https://inventory.vendor-example.com/data?api_key=secret', HOST),
    ('https://inventory.vendor-example.com/data#fragment', HOST),
    ('https://127.0.0.1/data', '127.0.0.1'),
    ('https://localhost.local/data', 'localhost.local'),
    ('https://inventory.vendor-example.com/data', 'VENDOR-EXAMPLE.COM'),
    ('https://inventory.vendor-example.com/data\nBAD', HOST),
])
def test_only_pinned_https_host_is_allowed(bad_url, bad_host):
    with pytest.raises(HttpsSupplierError):
        HttpsJsonSupplierAdapter(endpoint=bad_url, expected_host=bad_host,
                                 bearer_token='TOKEN', session=FakeSession())


@pytest.mark.parametrize('token', ['', ' ', ' hello ', 'abc\nheader: evil'])
def test_secret_must_be_nonempty_no_control_chars(token):
    with pytest.raises(HttpsSupplierError):
        HttpsJsonSupplierAdapter(endpoint=URL, expected_host=HOST,
                                 bearer_token=token, session=FakeSession())


def test_non_200_is_fail_closed_even_redirect():
    adapter, session, _ = source(response=FakeResponse(b'', status=302))
    with pytest.raises(HttpsSupplierError, match='HTTP 200'):
        adapter.fetch()
    assert session.calls[0][1]['allow_redirects'] is False


@pytest.mark.parametrize('data,ctype', [
    (b'<html>bad</html>', 'text/html'),
    (b'{bad', 'application/json'),
    (b'[]', 'text/plain'),
    (b'{}', 'application/json'),
    (b'\xff', 'application/json'),
])
def test_invalid_http_payloads_rejected(data, ctype):
    adapter, _, _ = source(response=FakeResponse(data, content_type=ctype))
    with pytest.raises(HttpsSupplierError):
        adapter.fetch()


def test_too_many_response_bytes_blocked_in_stream():
    adapter, _, _ = source(response=FakeResponse(b' '*(HttpsJsonSupplierAdapter.MAX_BYTES+1)))
    with pytest.raises(HttpsSupplierError, match='maximum size'):
        adapter.fetch()


def test_too_many_rows_blocked_before_normalization():
    adapter, _, _ = source(data=[{}]*(HttpsJsonSupplierAdapter.MAX_ROWS+1))
    with pytest.raises(HttpsSupplierError, match='bounded'):
        adapter.fetch()


def test_duplicate_sku_blocked():
    adapter, _, _ = source(data=[rows()[0], rows()[0]])
    with pytest.raises(HttpsSupplierError, match='row validation'):
        adapter.fetch()


def test_wrong_row_type_blocked():
    adapter, _, _ = source(data=[dict(rows()[0], available=True)])
    with pytest.raises(HttpsSupplierError, match='row validation'):
        adapter.fetch()


def test_transport_failure_never_exposes_secret():
    adapter, _, _ = source(error=requests.ConnectionError('private TOP_SECRET_TEST_TOKEN'))
    with pytest.raises(HttpsSupplierError) as exc:
        adapter.fetch()
    assert 'TOP_SECRET_TEST_TOKEN' not in str(exc.value)
    assert 'transport' in str(exc.value)


def test_source_timestamp_from_http_is_still_required(tmp_path):
    adapter, _, _ = source(data=rows(NOW-timedelta(days=3)))
    snap = adapter.fetch()
    result = build_supplier_products_dry_run(
        products=snap.products, feed_digest=snap.content_sha256,
        mapping_path=mappings(tmp_path), supplier_code='demo_supplier',
        snapshot_reader=lambda _: pytest.fail('stale feed must not read V1'), now=NOW)
    assert result.status is FeedGateStatus.STALE_FEED
    assert result.plan is None and result.execution_authorized is False


def test_missing_mapping_blocks_https_plan(tmp_path):
    adapter, _, _ = source(data=[rows()[0]])
    snap=adapter.fetch()
    result=build_supplier_products_dry_run(
        products=snap.products, feed_digest=snap.content_sha256,
        mapping_path=mappings(tmp_path), supplier_code='demo_supplier',
        snapshot_reader=lambda _: pytest.fail('missing mapping must not read V1'), now=NOW)
    assert result.status is FeedGateStatus.MISSING_MAPPED_SKU


def test_bad_remote_digest_blocked(tmp_path):
    adapter, _, _ = source()
    snap=adapter.fetch()
    with pytest.raises(FeedPlanError, match='SHA-256'):
        build_supplier_products_dry_run(
            products=snap.products, feed_digest='not-a-digest',
            mapping_path=mappings(tmp_path), supplier_code='demo_supplier',
            snapshot_reader=reader, now=NOW)


def test_cli_missing_token_fails_without_network(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv('SUPPLIER_FEED_TOKEN', raising=False)
    result = cli_main([
        '--endpoint', URL, '--expected-host', HOST,
        '--supplier', 'demo_supplier', '--mappings', str(mappings(tmp_path))])
    out=capsys.readouterr().out
    assert result == 2 and 'BLOCKED' in out
    assert 'SHOPIFY WRITES: 0' in out


def test_cli_never_uses_shopify_auth_token_name(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv('SHOPIFY_CLIENT_SECRET', 'do-not-send')
    result=cli_main([
        '--endpoint', URL, '--expected-host', HOST, '--token-env', 'SHOPIFY_CLIENT_SECRET',
        '--supplier', 'demo_supplier', '--mappings', str(mappings(tmp_path))])
    assert result == 2
    assert 'FeedPlanError' in capsys.readouterr().out


def test_cli_success_is_still_unverified_ownership(monkeypatch, capsys, tmp_path):
    # CLI must work end-to-end against an isolated V1-shaped database + fake transport.
    fake, _, _=source(data=rows(datetime.now(timezone.utc)))
    monkeypatch.setattr('scripts.supplier_https_feed_to_plan_readonly.HttpsJsonSupplierAdapter',
                        lambda **kwargs: fake)
    monkeypatch.setenv('SUPPLIER_FEED_TOKEN', 'test-token')
    v1=tmp_path/'v1.db'
    with sqlite3.connect(v1) as db:
        db.executescript('''
            CREATE TABLE variants (shopify_variant_id TEXT PRIMARY KEY, sku TEXT, inventory_quantity INTEGER);
            CREATE TABLE variant_costs (shopify_variant_id TEXT, unit_cost TEXT,
                currency_code TEXT, cost_source TEXT);
        ''')
        db.executemany('INSERT INTO variants VALUES (?,?,?)', [
            ('gid://shopify/ProductVariant/111','AUTO-Cap-001',26),
            ('gid://shopify/ProductVariant/222','AUTO-shirt-L',42),
        ])
        db.executemany('INSERT INTO variant_costs VALUES (?,?,?,?)', [
            ('gid://shopify/ProductVariant/111','4.25','USD','TEST'),
            ('gid://shopify/ProductVariant/222','3.00','USD','TEST'),
        ])
    result=cli_main([
        '--endpoint', URL, '--expected-host', HOST,
        '--supplier', 'demo_supplier', '--mappings', str(mappings(tmp_path)),
        '--v1-db', str(v1),
    ])
    output=capsys.readouterr().out
    assert result == 0 and 'UNVERIFIED_OWNERSHIP' in output
    assert 'PLANNED CHANGES: 2' in output
    assert 'EXECUTION ALLOWED: False' in output
    assert 'test-token' not in output
    with sqlite3.connect(f'file:{v1}?mode=ro', uri=True) as db:
        assert db.execute('SELECT count(*) FROM variants').fetchone()[0] == 2
