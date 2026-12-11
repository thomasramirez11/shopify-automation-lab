"""Offline tests for independent readback + V1 transition correlation."""
from datetime import datetime, timezone, timedelta
import sqlite3
from pathlib import Path

import pytest
from test_cj_lab_prepare_local import save
from test_cj_lab_location_review_readonly import FakeShop
from supplier.lifecycle import cj_lab_reconciliation as recon
from supplier.lifecycle import cj_lab_live_execution as live
from supplier.lifecycle import cj_lab_simulated_execution as sim
import scripts.cj_lab_reconcile_readonly as cli


@pytest.fixture
def scenario(tmp_path,monkeypatch):
    for key in (live.SWITCH,'SUPPLIER_SYNC_LIVE_WRITES'):
        monkeypatch.delenv(key,raising=False)
    paths={k:tmp_path/(k+'.db') for k in ('prep','sim','journal','v1','output')}
    rec,_=save(paths['prep'])
    sim.run_simulation(preparation_db=paths['prep'],simulation_db=paths['sim'],preparation_id=rec.preparation_id,
        evidence_sha256=rec.evidence_sha256,consent=sim.simulation_consent(rec))
    live.claim_once(paths['journal'],rec)
    live.record_receipt(paths['journal'],rec,recon.ACK)
    claim=recon.claim_evidence(paths['journal'],rec)
    start=datetime.fromisoformat(claim['claimed_at_utc']).replace(microsecond=0)+timedelta(seconds=1)
    end=start+timedelta(seconds=1)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None): return (end+timedelta(seconds=1)).astimezone(tz)
    monkeypatch.setattr(recon,'datetime',Clock)
    fmt=lambda t:t.strftime('%Y-%m-%d %H:%M:%S')
    run=rec.review.v1_sync_run+1
    with sqlite3.connect(paths['v1']) as db:
        db.executescript('''CREATE TABLE sync_runs(id INTEGER PRIMARY KEY,status TEXT,started_at TEXT,completed_at TEXT,variants_seen INTEGER);
          CREATE TABLE variants(shopify_variant_id TEXT,shopify_product_id TEXT,sku TEXT,inventory_item_id TEXT,inventory_quantity INTEGER,synced_at TEXT);
          CREATE TABLE variant_changes(id INTEGER PRIMARY KEY,shopify_variant_id TEXT,field_name TEXT,old_value TEXT,new_value TEXT,detected_at TEXT);''')
        db.execute('INSERT INTO sync_runs VALUES(?,?,?,?,?)',(run,'success',fmt(start),fmt(end),6))
        db.execute('INSERT INTO variants VALUES(?,?,?,?,?,?)',(live.VARIANT,live.PRODUCT,live.SKU,live.ITEM,5,fmt(start)))
        db.execute('INSERT INTO variant_changes VALUES(?,?,?,?,?,?)',(1,live.VARIANT,'inventory_quantity','0','5',fmt(start)))
    c=FakeShop(); c.api_version=live.API_VERSION
    c.variant['productVariant']['inventoryQuantity']=5
    c.level['inventoryItem']['inventoryLevel']['quantities'][0]['quantity']=5
    monkeypatch.setattr(cli,'PATHS',paths)
    monkeypatch.setattr(cli,'make_shopify_client',lambda:c)
    return paths,rec,run,c


def evaluate(s):
    p,r,n,c=s
    return recon.evaluate(**p,run_id=n,client_factory=lambda:c)


def record(s):
    p,r,n,c=s
    return recon.record(**p,run_id=n,client_factory=lambda:c)


def test_read_record_replay_inspect(scenario):
    p,r,n,c=scenario
    originals={k:x.read_bytes() for k,x in p.items() if k!='output'}
    assert recon.inspect(**p) is None
    e=evaluate(scenario); assert e['status']=='MATCH' and e['v1']['run_id']==n
    assert not p['output'].exists()
    a,new=record(scenario); assert new and a==e
    b,new=record(scenario); assert not new and b==a
    c.calls.clear(); assert recon.inspect(**p)==a and not c.calls
    assert all(p[k].read_bytes()==v for k,v in originals.items())


@pytest.mark.parametrize('sql',[
    "UPDATE sync_runs SET status='failed'", "UPDATE sync_runs SET status='running'",
    "UPDATE sync_runs SET started_at='2000-01-01 00:00:00'",
    "UPDATE sync_runs SET completed_at='2000-01-01 00:00:00'",
    "UPDATE sync_runs SET variants_seen=0", "UPDATE variants SET sku='wrong'",
    "UPDATE variants SET shopify_product_id='wrong'", "UPDATE variants SET inventory_quantity=0",
    "UPDATE variants SET inventory_item_id='wrong'", "UPDATE variants SET shopify_variant_id='wrong'",
    "UPDATE variants SET synced_at='2000-01-01 00:00:00'", "DELETE FROM variants",
    "DELETE FROM variant_changes", "UPDATE variant_changes SET old_value='1'",
    "UPDATE variant_changes SET new_value='4'", "UPDATE variant_changes SET field_name='price'",
    "INSERT INTO variant_changes SELECT 2,shopify_variant_id,field_name,old_value,new_value,detected_at FROM variant_changes",
    "INSERT INTO sync_runs SELECT id+1,'running',started_at,completed_at,variants_seen FROM sync_runs",
])
def test_bad_v1(scenario,sql):
    p,_,_,c=scenario
    with sqlite3.connect(p['v1']) as db: db.execute(sql)
    with pytest.raises(recon.ReconciliationError): evaluate(scenario)
    assert not c.calls and not p['output'].exists()


@pytest.mark.parametrize('receipt',['DISPATCH_CLAIMED_OUTCOME_UNKNOWN','UNKNOWN_REQUIRES_REVIEW','USER_ERRORS_REQUIRE_REVIEW','NOT_SENT_AFTER_CLAIM'])
def test_no_ack(scenario,receipt):
    p,_,_,c=scenario
    with sqlite3.connect(p['journal']) as db: db.execute('UPDATE cj_lab_live_claim SET receipt=?',(receipt,))
    with pytest.raises(recon.ReconciliationError): evaluate(scenario)
    assert not c.calls


@pytest.mark.parametrize('kind',['location','aggregate','draft','shop','sku','tracking','api'])
def test_live_mismatch(scenario,kind):
    p,_,_,c=scenario
    if kind=='location': c.level['inventoryItem']['inventoryLevel']['quantities'][0]['quantity']=0
    elif kind=='aggregate': c.variant['productVariant']['inventoryQuantity']=6
    elif kind=='draft': c.variant['productVariant']['product']['status']='ACTIVE'
    elif kind=='shop': c.shop['shop']['id']='gid://shopify/Shop/1'
    elif kind=='sku': c.variant['productVariant']['sku']='wrong'
    elif kind=='tracking': c.variant['productVariant']['inventoryItem']['tracked']=False
    else: c.api_version='2026-01'
    with pytest.raises(ValueError): record(scenario)
    assert not p['output'].exists()


def test_fence(scenario):
    c=scenario[3]; f=recon.PinnedReadFence(c)
    with pytest.raises(recon.ReconciliationError): f.graphql('mutation Nope {}',{})
    with pytest.raises(recon.ReconciliationError): f.graphql(recon.INVENTORY_READBACK_QUERY,{'inventoryItemId':'wrong','locationId':live.LOCATION})
    assert not c.calls


def test_registry_integrity(scenario):
    p,*_=scenario; record(scenario)
    with sqlite3.connect(p['output']) as db:
        with pytest.raises(sqlite3.IntegrityError): db.execute('DELETE FROM cj_lab_reconciliation')
        with pytest.raises(sqlite3.IntegrityError): db.execute("UPDATE cj_lab_reconciliation SET evidence_sha256='wrong'")
        db.execute('DROP TRIGGER immutable_update')
        db.execute("UPDATE cj_lab_reconciliation SET evidence_sha256='wrong'")
    with pytest.raises(recon.ReconciliationError): recon.inspect(**p)


def test_alias(scenario):
    p,r,n,c=scenario
    with pytest.raises(live.LiveLabError): recon.evaluate(**(p|{'output':p['v1']}),run_id=n,client_factory=lambda:c)
    assert not c.calls


@pytest.mark.parametrize('key',[live.SWITCH,'SUPPLIER_SYNC_LIVE_WRITES'])
def test_guard(scenario,monkeypatch,key):
    monkeypatch.setenv(key,'false')
    with pytest.raises(live.LiveLabError): evaluate(scenario)


def test_cli(scenario,capsys):
    p,r,n,c=scenario
    assert cli.main(['--read','--sync-run',str(n)])==0
    assert 'DURABLE RECORD: NOT WRITTEN' in capsys.readouterr().out
    assert cli.main(['--record','--sync-run',str(n)])==0
    assert 'DURABLE RECORD: NEW MATCH' in capsys.readouterr().out
    c.calls.clear(); assert cli.main(['--inspect'])==0
    assert 'NETWORK CALLS: 0' in capsys.readouterr().out and not c.calls
