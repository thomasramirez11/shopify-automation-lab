"""Pinned live pathway tests: no provider network or real credentials."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone, timedelta
import sqlite3
from types import SimpleNamespace

import pytest
from test_cj_lab_prepare_local import save
from test_cj_lab_location_review_readonly import FakeShop, review
from supplier.lifecycle import cj_lab_live_execution as live
from supplier.lifecycle import cj_lab_simulated_execution as sim
import scripts.cj_lab_live_execution as app


@pytest.fixture
def lab(tmp_path,monkeypatch):
    monkeypatch.delenv('SUPPLIER_SYNC_LIVE_WRITES',raising=False)
    monkeypatch.delenv(live.SWITCH,raising=False)
    prep,sdb,journal=(tmp_path/x for x in ('prep.db','sim.db','live.db'))
    rec,_=save(prep)
    sim.run_simulation(preparation_db=prep,simulation_db=sdb,preparation_id=rec.preparation_id,
        evidence_sha256=rec.evidence_sha256,consent=sim.simulation_consent(rec))
    c=FakeShop(); c.api_version=live.API_VERSION
    for name,value in [('PREPARATION',prep),('SIMULATION',sdb),('JOURNAL',journal)]:
        monkeypatch.setattr(app,name,value)
    monkeypatch.setattr(app,'fresh',lambda:(c,rec.review,datetime.now(timezone.utc)))
    monkeypatch.setattr(app,'make_shopify_client',lambda:c)
    return rec,prep,sdb,journal,c


def execute(lab,**overrides):
    rec,_,_,path,c=lab
    args=dict(rec=rec,path=path,client=c,review=rec.review,captured=datetime.now(timezone.utc),
        approved_sha=live.request_sha(rec),confirmation=live.consent(rec))
    return live.execute_once(**(args|overrides))


def ack(rec):
    return {'data':{'inventorySetQuantities':{'userErrors':[], 'inventoryAdjustmentGroup':{
        'reason':'correction','referenceDocumentUri':live.request_for(rec)['variables']['input']['referenceDocumentUri'],
        'changes':[{'name':'available','delta':5,'quantityAfterChange':5}]}}}}


def test_contract(lab):
    r,*_=lab; p=live.request_for(r); q=p['variables']['input']['quantities']
    assert q==[{'inventoryItemId':live.ITEM,'locationId':live.LOCATION,'quantity':5,'changeFromQuantity':0}]
    assert p['variables']['idempotencyKey']==r.preparation_id and '@idempotent' in p['query']
    assert len(live.request_sha(r))==64 and live.request_sha(r) in live.consent(r)


def test_saved_rehearsal_required(lab):
    r,prep,sdb,*_=lab
    assert live.load_prepared(prep,sdb)==r
    sdb.unlink()
    with pytest.raises(live.LiveLabError): live.load_prepared(prep,sdb)


@pytest.mark.parametrize('switch',[None,'false','TRUE',''])
def test_switch_off(lab,monkeypatch,switch):
    if switch is not None: monkeypatch.setenv(live.SWITCH,switch)
    monkeypatch.setattr(live,'send_http_once',lambda *a:pytest.fail('mutation'))
    with pytest.raises(live.LiveLabError): execute(lab)
    assert not lab[3].exists()


@pytest.mark.parametrize('kwargs',[{'approved_sha':'f'*64},{'approved_sha':True},{'confirmation':'wrong'},
    {'confirmation':None},{'captured':datetime.now(timezone.utc)-timedelta(minutes=5)},
    {'captured':datetime.now(timezone.utc)+timedelta(minutes=5)}])
def test_invalid_approval_or_age(lab,monkeypatch,kwargs):
    monkeypatch.setenv(live.SWITCH,'true')
    monkeypatch.setattr(live,'send_http_once',lambda *a:pytest.fail('mutation'))
    with pytest.raises(ValueError): execute(lab,**kwargs)
    assert not lab[3].exists()


@pytest.mark.parametrize('change',[{'v1_sync_run':81},{'managed_observed':26,'review_quantity':24},
    {'shipping_methods':('other',)},{'hypothetical_quantity':4},{'inventory_authority_verified':True},
    {'shop_id':'wrong'},{'baseline_available':1}])
def test_drift(lab,monkeypatch,change):
    monkeypatch.setenv(live.SWITCH,'true')
    monkeypatch.setattr(live,'send_http_once',lambda *a:pytest.fail('mutation'))
    with pytest.raises(ValueError): execute(lab,review=replace(lab[0].review,**change))
    assert not lab[3].exists()


@pytest.mark.parametrize('attr,value',[('store_domain','other.myshopify.com'),('api_version','2026-01')])
def test_wrong_client(lab,monkeypatch,attr,value):
    monkeypatch.setenv(live.SWITCH,'true'); setattr(lab[4],attr,value)
    with pytest.raises(live.LiveLabError): execute(lab)
    assert not lab[3].exists()


@pytest.mark.parametrize('outcome',['ack','error','timeout','malformed'])
def test_dispatch_once_and_persist(lab,monkeypatch,outcome):
    r,_,_,p,_=lab; calls=[]
    monkeypatch.setenv(live.SWITCH,'true')
    def send(c,rec):
        calls.append(1); assert live.inspect_claim(p,r)==live.CLAIMED
        if outcome=='timeout': raise TimeoutError('secret must not persist')
        if outcome=='error': return {'inventorySetQuantities':{'userErrors':[{'message':'secret'}],'inventoryAdjustmentGroup':None}}
        if outcome=='malformed': return {'unknown':'secret'}
        return ack(rec)
    monkeypatch.setattr(live,'send_http_once',send)
    expected={'ack':'ACKNOWLEDGED_NEEDS_READBACK','error':'USER_ERRORS_REQUIRE_REVIEW',
              'timeout':'UNKNOWN_REQUIRES_REVIEW','malformed':'UNKNOWN_REQUIRES_REVIEW'}[outcome]
    assert execute(lab)==(expected,1) and live.inspect_claim(p,r)==expected
    with pytest.raises(live.LiveLabError): execute(lab)
    assert calls==[1] and b'secret' not in p.read_bytes()


def test_interruption_does_not_retry(lab,monkeypatch):
    monkeypatch.setenv(live.SWITCH,'true')
    def crash(*a): raise KeyboardInterrupt()
    monkeypatch.setattr(live,'send_http_once',crash)
    with pytest.raises(KeyboardInterrupt): execute(lab)
    assert live.inspect_claim(lab[3],lab[0])==live.CLAIMED
    with pytest.raises(live.LiveLabError): execute(lab)


def test_concurrent_claim(lab,monkeypatch):
    monkeypatch.setenv(live.SWITCH,'true'); calls=[]
    def send(c,r): calls.append(1); return ack(r)
    monkeypatch.setattr(live,'send_http_once',send)
    def attempt(_):
        try: return execute(lab)
        except (live.LiveLabError,sqlite3.Error): return 'blocked'
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(attempt,range(2)))
    assert len(calls)==1 and results.count(('ACKNOWLEDGED_NEEDS_READBACK',1))==1


@pytest.mark.parametrize('damage',['empty','missing-row','bad-hash','foreign'])
def test_bad_journal_blocks(lab,monkeypatch,damage):
    p=lab[3]; r=lab[0]
    if damage=='empty': p.touch()
    elif damage=='foreign':
        with sqlite3.connect(p) as db: db.execute('CREATE TABLE other(x)')
    else:
        live.claim_once(p,r)
        with sqlite3.connect(p) as db:
            db.execute('DELETE FROM cj_lab_live_claim' if damage=='missing-row' else "UPDATE cj_lab_live_claim SET request_sha256='bad'")
    monkeypatch.setenv(live.SWITCH,'true')
    with pytest.raises(live.LiveLabError): execute(lab)


@pytest.mark.parametrize('q,status',[(0,'BASELINE_OBSERVED_NO_RETRY'),(5,'TARGET_OBSERVED'),(3,'DIVERGENCE_NO_RETRY')])
def test_readback(lab,q,status):
    c=lab[4]; c.level['inventoryItem']['inventoryLevel']['quantities'][0]['quantity']=q
    assert live.classify_quantity(live.read_quantity(c))==status


@pytest.mark.parametrize('bad',[False,'5',None])
def test_readback_invalid(lab,bad):
    c=lab[4]; c.level['inventoryItem']['inventoryLevel']['quantities'][0]['quantity']=bad
    with pytest.raises(live.LiveLabError): live.read_quantity(c)


def test_cli_review_readonly(lab,monkeypatch,capsys):
    monkeypatch.setattr(live,'send_http_once',lambda *a:pytest.fail('mutation'))
    assert app.main(['--review'])==0
    out=capsys.readouterr().out
    assert 'LIVE_LAB_REQUEST_REVIEW_READY' in out and 'SHOPIFY WRITE AUTHORIZED: False' in out
    assert not lab[3].exists()


def test_cli_inspect_offline(lab,monkeypatch,capsys):
    monkeypatch.setattr(app,'fresh',lambda:pytest.fail('network'))
    assert app.main(['--inspect'])==0 and 'EXISTING LIVE CLAIM: NONE' in capsys.readouterr().out


def test_cli_recover_requires_claim(lab,monkeypatch):
    monkeypatch.setattr(app,'observe',lambda:pytest.fail('network'))
    assert app.main(['--recover'])==2


def test_cli_recover_never_sends(lab,monkeypatch,capsys):
    live.claim_once(lab[3],lab[0]); c=lab[4]
    c.level['inventoryItem']['inventoryLevel']['quantities'][0]['quantity']=5
    monkeypatch.setattr(live,'send_http_once',lambda *a:pytest.fail('mutation'))
    assert app.main(['--recover'])==0
    assert 'TARGET_OBSERVED' in capsys.readouterr().out


def test_cli_old_switch_blocks(lab,monkeypatch):
    monkeypatch.setenv('SUPPLIER_SYNC_LIVE_WRITES','true')
    monkeypatch.setattr(app,'fresh',lambda:pytest.fail('network'))
    assert app.main(['--review'])==2


def test_transport_no_redirect_or_retry(lab,monkeypatch):
    import requests
    r,_,_,_,c=lab; c.access_token='dummy'; calls=[]
    class Session:
        trust_env=True
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def mount(self,prefix,adapter): assert prefix=='https://' and adapter.max_retries.total==0
        def post(self,url,**kw):
            calls.append(url); assert self.trust_env is False and kw['allow_redirects'] is False and kw['verify'] is True
            assert kw['json']==live.request_for(r)
            return SimpleNamespace(status_code=200,headers={'X-Shopify-API-Version':live.API_VERSION},json=lambda:ack(r))
    monkeypatch.setattr(requests,'Session',Session)
    assert live.send_http_once(c,r)==ack(r) and len(calls)==1

@pytest.mark.parametrize('change',[{'delta':4},{'quantityAfterChange':6}])
def test_unexpected_ack_delta_or_quantity(lab,change):
    raw=ack(lab[0]); raw['data']['inventorySetQuantities']['inventoryAdjustmentGroup']['changes'][0].update(change)
    assert live.classify_receipt(raw,lab[0])=='UNKNOWN_REQUIRES_REVIEW'


def test_duplicate_available_ack(lab):
    raw=ack(lab[0]); changes=raw['data']['inventorySetQuantities']['inventoryAdjustmentGroup']['changes']
    changes.append(dict(changes[0]))
    assert live.classify_receipt(raw,lab[0])=='UNKNOWN_REQUIRES_REVIEW'


def test_cli_execute_full_flow_with_stub_transport(lab,monkeypatch,capsys):
    r,_,_,p,c=lab
    monkeypatch.setenv(live.SWITCH,'true')
    calls=[]
    def send(client,rec):
        calls.append(1)
        assert live.inspect_claim(p,r)==live.CLAIMED
        c.level['inventoryItem']['inventoryLevel']['quantities'][0]['quantity']=5
        return ack(rec)
    monkeypatch.setattr(live,'send_http_once',send)
    args=['--execute','--request-sha256',live.request_sha(r),'--confirm',live.consent(r)]
    assert app.main(args)==0
    out=capsys.readouterr().out
    assert 'ACKNOWLEDGED_NEEDS_READBACK' in out and 'TARGET_OBSERVED' in out
    assert app.main(args)==2 and calls==[1]


def test_cli_execute_wrong_consent_before_fresh_reads(lab,monkeypatch):
    monkeypatch.setenv(live.SWITCH,'true')
    monkeypatch.setattr(app,'fresh',lambda:pytest.fail('network'))
    assert app.main(['--execute','--request-sha256','wrong','--confirm','wrong'])==2
    assert not lab[3].exists()


def test_receipt_write_failure_preserves_claim(lab,monkeypatch):
    monkeypatch.setenv(live.SWITCH,'true')
    calls=[]
    def send(c,r): calls.append(1); return ack(r)
    def fail(*a): raise OSError('disk failure')
    monkeypatch.setattr(live,'send_http_once',send)
    monkeypatch.setattr(live,'record_receipt',fail)
    with pytest.raises(OSError): execute(lab)
    assert live.inspect_claim(lab[3],lab[0])==live.CLAIMED
    with pytest.raises(live.LiveLabError): execute(lab)
    assert calls==[1]


@pytest.mark.parametrize('change',[('status_code',302),('status_code',503),('headers',{'X-Shopify-API-Version':'2026-10'})])
def test_transport_uncertain_never_redirects_or_retries(lab,monkeypatch,change):
    import requests
    r,_,_,_,c=lab; c.access_token='dummy'; calls=[]
    reply=SimpleNamespace(status_code=200,headers={'X-Shopify-API-Version':live.API_VERSION},json=lambda:ack(r))
    setattr(reply,*change)
    class Session:
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def mount(self,*a): pass
        def post(self,*a,**kw): calls.append(1); assert kw['allow_redirects'] is False; return reply
    monkeypatch.setattr(requests,'Session',Session)
    with pytest.raises(live.LiveLabError): live.send_http_once(c,r)
    assert calls==[1]
