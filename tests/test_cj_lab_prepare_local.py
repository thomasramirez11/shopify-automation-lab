"""Offline preparation tests; no real credentials or network needed."""
from dataclasses import replace
from datetime import datetime, timezone, timedelta
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import pytest
from test_cj_lab_location_review_readonly import review
from test_cj_bounded_test_plan_readonly import report
from supplier.lifecycle.cj_lab_preparation import (
    PreparationError, STATE, consent_phrase, inspect_preparation, record_preparation, validate_review,
)
import scripts.cj_lab_prepare_local as app


def save(path, r=None, **kw):
    r = r if r is not None else review()
    args = dict(path=path, review=r, approved_sha256=r.review_sha256,
                consent=consent_phrase(r), captured_at_utc=datetime.now(timezone.utc))
    args.update(kw)
    return record_preparation(**args)


def test_missing_inspect(tmp_path):
    p = tmp_path/'lab.db'
    assert inspect_preparation(p) is None and not p.exists()


def test_persist_restart_replay(tmp_path):
    p = tmp_path/'lab.db'
    a, new = save(p)
    assert new and a.state == STATE and a.shopify_write_authorized is False
    assert inspect_preparation(p) == a
    b, new = save(p)
    assert not new and a == b
    assert a.review.hypothetical_quantity == 5 and len(a.evidence_sha256) == 64


@pytest.mark.parametrize('kw', [{'approved_sha256':'f'*64},{'approved_sha256':None},
    {'consent':'wrong'},{'consent':True}, {'captured_at_utc':datetime.now(timezone.utc)-timedelta(minutes=4)},
    {'captured_at_utc':datetime.now(timezone.utc)+timedelta(minutes=4)},
    {'captured_at_utc':datetime.now()}, {'captured_at_utc':None}])
def test_denied_no_db(tmp_path,kw):
    p=tmp_path/'lab.db'
    with pytest.raises(PreparationError): save(p,**kw)
    assert not p.exists()


@pytest.mark.parametrize('change', [{'shop_id':'wrong'},{'shop_domain':'wrong'},{'product_id':'wrong'},
    {'variant_id':'wrong'},{'inventory_item_id':'wrong'},{'location_id':'wrong'},{'sku':'wrong'},
    {'cj_pid':'wrong'},{'cj_vid':'wrong'},{'origin':'CN'},{'destination':'CO'},{'area_id':'1'},
    {'baseline_available':1},{'baseline_available':False},{'hypothetical_quantity':6},
    {'hypothetical_quantity':4},{'managed_observed':2},{'review_quantity':24},{'lab_cap':True},
    {'v1_sync_run':0},{'mapping_sha256':'bad'},{'shipping_methods':()},
    {'shipping_methods':('x','x')},{'shopify_write_authorized':True},
    {'inventory_authority_verified':True},{'shopify_target_generated':True},
    {'supplier_source_timestamp_verified':True},{'fulfillment_guaranteed':True}])
def test_invalid_review(tmp_path, change):
    p=tmp_path/'lab.db'; r=replace(review(), **change)
    with pytest.raises(PreparationError): validate_review(r)
    with pytest.raises(PreparationError): record_preparation(path=p,review=r,
        approved_sha256=r.review_sha256, consent='bad',captured_at_utc=datetime.now(timezone.utc))
    assert not p.exists()


def test_conflicting_review_preserves_record(tmp_path):
    p=tmp_path/'lab.db'; a,_=save(p)
    with pytest.raises(PreparationError): save(p, review(cap=4))
    assert inspect_preparation(p)==a


def test_corruption_blocks(tmp_path):
    p=tmp_path/'lab.db'; save(p)
    with sqlite3.connect(p) as db: db.execute("UPDATE cj_lab_preparation SET evidence_sha256='bad'")
    with pytest.raises(PreparationError): inspect_preparation(p)
    with pytest.raises(PreparationError): save(p)


def test_foreign_database_is_not_adopted(tmp_path):
    # An existing unrelated SQLite database must not be treated as our registry.
    p=tmp_path/'lab.db'
    with sqlite3.connect(p) as db: db.execute('CREATE TABLE other(id INTEGER)')
    with pytest.raises(PreparationError): inspect_preparation(p)
    with pytest.raises(PreparationError): save(p)
    with sqlite3.connect(p) as db: assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()==[('other',)]


def test_concurrent_identical_preparation(tmp_path):
    p=tmp_path/'lab.db'; r=review()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=list(pool.map(lambda _:save(p,r),range(2)))
    assert a[0]==b[0] and sum((a[1],b[1]))==1


@pytest.fixture
def cli(monkeypatch,tmp_path):
    monkeypatch.delenv('SUPPLIER_SYNC_LIVE_WRITES', raising=False)
    monkeypatch.setattr(app,'DATABASE',tmp_path/'lab.db')
    from types import SimpleNamespace
    monkeypatch.setattr(app,'load_linked_report',lambda **kw: SimpleNamespace(stock=SimpleNamespace(captured_at_utc=datetime.now(timezone.utc))))
    monkeypatch.setattr(app,'make_shopify_client',lambda:object())
    monkeypatch.setattr(app,'review_lab_location',lambda *a,**kw:review())
    return app.DATABASE


def test_cli_review_and_record(cli,capsys):
    assert app.main(['--read'])==0 and not cli.exists()
    assert 'LOCAL_PREPARATION_REVIEW_ONLY' in capsys.readouterr().out
    r=review()
    args=['--record','--review-sha256',r.review_sha256,'--confirm',consent_phrase(r)]
    assert app.main(args)==0 and cli.exists()
    assert 'LOCAL_PREPARATION_RECORDED' in capsys.readouterr().out
    assert app.main(args)==0 and 'ALREADY_RECORDED' in capsys.readouterr().out


def test_cli_inspect_no_network(cli,monkeypatch,capsys):
    save(cli)
    monkeypatch.setattr(app,'load_linked_report',lambda **kw:pytest.fail('network'))
    assert app.main(['--inspect'])==0
    assert 'LOCAL_PREPARATION_INSPECTED' in capsys.readouterr().out


@pytest.mark.parametrize('args', [['--record'],['--record','--confirm','bad'],
    ['--read','--review-sha256','a'],['--inspect','--confirm','bad']])
def test_cli_partial_consent(cli,monkeypatch,args):
    monkeypatch.setattr(app,'load_linked_report',lambda **kw:pytest.fail('network'))
    assert app.main(args)==2 and not cli.exists()


def test_cli_live_switch(cli,monkeypatch):
    monkeypatch.setenv('SUPPLIER_SYNC_LIVE_WRITES','true')
    monkeypatch.setattr(app,'load_linked_report',lambda **kw:pytest.fail('network'))
    assert app.main(['--read'])==2 and not cli.exists()


def test_cli_no_execute(cli):
    with pytest.raises(SystemExit): app.main(['--execute'])
