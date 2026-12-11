"""Offline fault injection for the pinned simulation; no API clients."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest

from test_cj_lab_prepare_local import save
from test_cj_lab_location_review_readonly import review
from supplier.lifecycle import cj_lab_simulated_execution as sim
import scripts.cj_lab_simulated_execution as app


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.delenv('SUPPLIER_SYNC_LIVE_WRITES', raising=False)
    prep, db = tmp_path/'prep.db', tmp_path/'simulation.db'
    rec, _ = save(prep)
    return rec, dict(preparation_db=prep, simulation_db=db,
        preparation_id=rec.preparation_id, evidence_sha256=rec.evidence_sha256)


def run(lab, **change):
    rec, kw = lab
    return sim.run_simulation(**(dict(kw, consent=sim.simulation_consent(rec)) | change))


def inspect(lab):
    _, kw = lab
    return sim.inspect_simulation(kw['preparation_db'],kw['simulation_db'])


def recover(lab):
    return sim.recover_simulation(**lab[1])


def test_success_restart_replay(lab):
    assert inspect(lab) is None
    before = lab[1]['preparation_db'].read_bytes()
    s, new = run(lab)
    assert new and s.state == sim.TARGET
    assert (s.dispatch_claims,s.fake_effects_committed,s.fake_available) == (1,1,5)
    assert s.shopify_write_authorized is False
    assert inspect(lab) == s and recover(lab) == s and run(lab) == (s,False)
    assert lab[1]['preparation_db'].read_bytes() == before


@pytest.mark.parametrize('change', [dict(preparation_id='bad'),dict(preparation_id=None),
    dict(evidence_sha256='0'*64),dict(evidence_sha256=True),dict(consent='wrong'),
    dict(consent=None),dict(consent=True),dict(consent='PREPARE LAB ONLY CJGD117239401AZ 0 TO 5 NO DISPATCH')])
def test_invalid_consent_creates_nothing(lab,change):
    with pytest.raises(sim.SimulationError): run(lab,**change)
    assert not lab[1]['simulation_db'].exists()


@pytest.mark.parametrize('value',['true','false',''])
def test_live_switch_blocks_all_modes(lab,monkeypatch,value):
    monkeypatch.setenv('SUPPLIER_SYNC_LIVE_WRITES',value)
    for call in (run,inspect,recover):
        with pytest.raises(sim.SimulationError): call(lab)
    assert not lab[1]['simulation_db'].exists()


def test_missing_preparation(lab):
    lab[1]['preparation_db'].unlink()
    with pytest.raises(sim.SimulationError): run(lab)
    assert not lab[1]['simulation_db'].exists()


def test_different_quantity(lab):
    p = lab[1]['preparation_db']; p.unlink()
    rec,_ = save(p, review(cap=4))
    with pytest.raises(sim.SimulationError): run(lab,preparation_id=rec.preparation_id,evidence_sha256=rec.evidence_sha256)
    assert not lab[1]['simulation_db'].exists()


def test_corrupt_preparation(lab):
    with sqlite3.connect(lab[1]['preparation_db']) as db:
        db.execute("UPDATE cj_lab_preparation SET evidence_sha256='bad'")
    with pytest.raises(sim.SimulationError): run(lab)
    assert not lab[1]['simulation_db'].exists()


def test_same_database(lab):
    p = lab[1]['preparation_db']; before=p.read_bytes()
    with pytest.raises(sim.SimulationError): run(lab,simulation_db=p)
    assert p.read_bytes()==before


def test_foreign_database(lab):
    p=lab[1]['simulation_db']
    with sqlite3.connect(p) as db: db.execute('CREATE TABLE other(id INTEGER)')
    before=p.read_bytes()
    with pytest.raises(sim.SimulationError): run(lab)
    assert p.read_bytes()==before


@pytest.mark.parametrize('after_apply',[False,True])
def test_timeout_no_resend(lab,monkeypatch,after_apply):
    original=sim._send_fake_once; calls=[]
    def timeout(*args):
        calls.append(1)
        if after_apply: original(*args)
        raise TimeoutError('simulated transport loss')
    monkeypatch.setattr(sim,'_send_fake_once',timeout)
    with pytest.raises(sim.SimulationError): run(lab)
    s=inspect(lab)
    assert s.state==sim.CLAIMED and s.fake_effects_committed==int(after_apply)
    assert run(lab)==(s,False)
    resolved=recover(lab)
    assert resolved.state==(sim.TARGET if after_apply else sim.BASELINE)
    assert run(lab)==(resolved,False) and calls==[1]


@pytest.mark.parametrize('after_apply',[False,True])
def test_process_interrupt_recovery(lab,monkeypatch,after_apply):
    original=sim._send_fake_once
    def crash(*args):
        if after_apply: original(*args)
        raise KeyboardInterrupt()
    monkeypatch.setattr(sim,'_send_fake_once',crash)
    with pytest.raises(KeyboardInterrupt): run(lab)
    assert inspect(lab).state==sim.CLAIMED
    s=recover(lab)
    assert s.state==(sim.TARGET if after_apply else sim.BASELINE)
    assert run(lab)==(s,False)


def test_compare_and_set_drift(lab,monkeypatch):
    original=sim._send_fake_once
    def drift(path,rec):
        with sqlite3.connect(path) as db: db.execute('UPDATE cj_lab_simulation SET fake_available=3')
        original(path,rec)
    monkeypatch.setattr(sim,'_send_fake_once',drift)
    with pytest.raises(sim.SimulationError): run(lab)
    s=recover(lab)
    assert (s.state,s.fake_available,s.fake_effects_committed)==(sim.DIVERGED,3,0)
    assert run(lab)==(s,False)


def test_target_observation_not_proof_of_our_effect(lab,monkeypatch):
    def unrelated_change(path,rec):
        with sqlite3.connect(path) as db: db.execute('UPDATE cj_lab_simulation SET fake_available=5')
        raise TimeoutError()
    monkeypatch.setattr(sim,'_send_fake_once',unrelated_change)
    with pytest.raises(sim.SimulationError): run(lab)
    s=recover(lab)
    assert s.state==sim.TARGET and s.fake_effects_committed==0


def test_readback_interruption(lab,monkeypatch):
    original=sim._observe
    def fail(*args): raise OSError('readback unavailable')
    monkeypatch.setattr(sim,'_observe',fail)
    with pytest.raises(sim.SimulationError): run(lab)
    assert inspect(lab).fake_effects_committed==1
    monkeypatch.setattr(sim,'_observe',original)
    assert recover(lab).state==sim.TARGET


def test_concurrent_replays_single_claim(lab):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _:run(lab),range(4)))
    assert sum(new for _,new in results)==1
    assert inspect(lab).fake_effects_committed==1
    assert inspect(lab).state==sim.TARGET


def test_recovery_before_fake_send_fences_later_dispatch(lab,monkeypatch):
    original=sim._send_fake_once
    def recover_first(path,rec):
        assert recover(lab).state==sim.BASELINE
        original(path,rec)
    monkeypatch.setattr(sim,'_send_fake_once',recover_first)
    with pytest.raises(sim.SimulationError): run(lab)
    assert inspect(lab).fake_effects_committed==0
    assert run(lab)[0].state==sim.BASELINE


def test_recover_missing_does_not_create(lab):
    with pytest.raises(sim.SimulationError): recover(lab)
    assert not lab[1]['simulation_db'].exists()


@pytest.mark.parametrize('statement', ["UPDATE cj_lab_simulation SET evidence_sha256='bad'",
    "UPDATE cj_lab_simulation SET preparation_id='bad'", "UPDATE cj_lab_simulation SET state='bad'",
    "UPDATE cj_lab_simulation SET claimed_at_utc='bad'", "UPDATE cj_lab_simulation SET fake_available=2"])
def test_inconsistent_simulation_blocks(lab,statement):
    run(lab)
    with sqlite3.connect(lab[1]['simulation_db']) as db: db.execute(statement)
    for call in (inspect,recover,run):
        with pytest.raises(sim.SimulationError): call(lab)


@pytest.fixture
def cli(lab,monkeypatch):
    rec,kw=lab
    monkeypatch.setattr(app,'PREPARATION_DB',kw['preparation_db'])
    monkeypatch.setattr(app,'SIMULATION_DB',kw['simulation_db'])
    return ['--preparation-id',rec.preparation_id,'--evidence-sha256',rec.evidence_sha256]


def test_cli_full_lifecycle(lab,cli,capsys):
    assert app.main(['--inspect'])==0 and 'NO_SIMULATION' in capsys.readouterr().out
    args=['--simulate',*cli,'--confirm',sim.simulation_consent(lab[0])]
    assert app.main(args)==0
    out=capsys.readouterr().out
    assert 'SIM_TARGET_OBSERVED' in out and 'FAKE EFFECTS COMMITTED: 1' in out and 'SHOPIFY WRITES: 0' in out
    assert app.main(args)==0 and 'NO REDISPATCH' in capsys.readouterr().out
    assert app.main(['--recover',*cli])==0 and 'NO REDISPATCH' in capsys.readouterr().out
    assert app.main(['--inspect'])==0 and 'FAKE AVAILABLE: 5' in capsys.readouterr().out


@pytest.mark.parametrize('args',[['--simulate'],['--recover'],['--inspect','--confirm','bad'],['--inspect','--preparation-id','bad']])
def test_cli_partial_args(lab,cli,args):
    assert app.main(args)==2
    assert not lab[1]['simulation_db'].exists()


def test_cli_no_live_mode(cli):
    with pytest.raises(SystemExit): app.main(['--execute'])


def test_offline_no_socket(lab,monkeypatch):
    import socket
    def forbidden(*args,**kwargs): pytest.fail('network attempted')
    monkeypatch.setattr(socket,'socket',forbidden)
    monkeypatch.setattr(socket,'create_connection',forbidden)
    assert run(lab)[0].state==sim.TARGET
    assert inspect(lab).state==sim.TARGET and recover(lab).state==sim.TARGET


def test_deleted_claim_in_existing_registry_does_not_redispatch(lab):
    run(lab)
    with sqlite3.connect(lab[1]['simulation_db']) as db:
        db.execute('DELETE FROM cj_lab_simulation')
    for call in (inspect,recover,run):
        with pytest.raises(sim.SimulationError): call(lab)
