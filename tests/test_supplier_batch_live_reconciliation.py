"""V2.8C real-source integration tests, using LOCAL fake Shopify and temp SQLite.

No credentials, real network, real inventory writes, or user's V1 database.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from supplier.batch.live_controlled_batch_sender import LiveAttemptStatus
from supplier.reconciliation.live_batch_reconcile import (
    BatchReconciliationBlocked, evaluate_batch_reconciliation,
    record_batch_reconciliation,
)
from test_supplier_batch_real_sender_checkpoint import setup

AFTER = '2030-01-01 12:00:00'
END = '2030-01-01 12:00:01'
EARLY = '2020-01-01 00:00:00'


def fixture(tmp_path, monkeypatch, *, response='ACK', changes=True, old_time=False,
            v1_quantities=None, sync_status='success'):
    client, sender, service, kw, archive = setup(tmp_path, result=response)
    monkeypatch.setenv('SUPPLIER_SYNC_LIVE_WRITES', 'true')
    attempt = sender.send_once(**kw)
    assert attempt.network_mutation_attempts == 1
    saved, events = archive.load_verified(kw['operation_id'])
    targets = saved.payload['variables']['input']['quantities']
    assert len(targets) == 2
    v1_file = tmp_path / 'v1_shopify.db'
    with sqlite3.connect(v1_file) as db:
        db.executescript('''
            CREATE TABLE sync_runs (id INTEGER PRIMARY KEY, status TEXT, started_at TEXT,
                                   completed_at TEXT, variants_seen INTEGER);
            CREATE TABLE variants (shopify_variant_id TEXT PRIMARY KEY, sku TEXT,
                inventory_item_id TEXT, inventory_quantity INTEGER, synced_at TEXT);
            CREATE TABLE variant_changes (id INTEGER PRIMARY KEY, shopify_variant_id TEXT,
                field_name TEXT, old_value TEXT, new_value TEXT, detected_at TEXT);
        ''')
        started = EARLY if old_time else AFTER
        db.execute('INSERT INTO sync_runs VALUES (?,?,?,?,?)', (76,sync_status,started,END,2))
        for i, (sku, item) in enumerate(zip(saved.payload['skus'], targets), start=1):
            quantity = (v1_quantities[i-1] if v1_quantities is not None else item['quantity'])
            variant_id = f'gid://shopify/ProductVariant/{i}'
            db.execute('INSERT INTO variants VALUES (?,?,?,?,?)', (
                variant_id, sku, item['inventoryItemId'], quantity, AFTER))
            if changes:
                db.execute('INSERT INTO variant_changes VALUES (?,?,?,?,?,?)', (
                    i, variant_id, 'inventory_quantity', str(item['changeFromQuantity']),
                    str(item['quantity']), AFTER))
    options = dict(operation_db=tmp_path/'durable_batches.db', v1_db=v1_file,
                   operation_id=kw['operation_id'], sync_run_id=76, client=client,
                   expected_shop_id=kw['expected_shop_id'],
                   expected_shop_domain=kw['budget'].store_domain)
    return client, service, kw, archive, options, attempt


def evaluate(options):
    return evaluate_batch_reconciliation(**options)


def test_ack_after_new_v1_sync_and_fresh_readback_matches(tmp_path, monkeypatch):
    client, _, _, _, options, attempt = fixture(tmp_path, monkeypatch)
    assert attempt.status is LiveAttemptStatus.ACKNOWLEDGED_NEEDS_RECONCILIATION
    evidence = evaluate(options)
    assert evidence.status == 'MATCH' and evidence.sync_run_id == 76
    assert len(evidence.items) == 2
    assert [x[3] for x in evidence.items] == [26,42]
    assert client.real_mutations == 1


def test_preview_does_not_write_reconciliation(tmp_path, monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    evaluate(options)
    with sqlite3.connect(options['operation_db']) as db:
        result=db.execute("SELECT name FROM sqlite_master WHERE name='supplier_live_batch_reconciliations'").fetchone()
    assert result is None


def test_record_match_is_append_only_and_repeat_idempotent(tmp_path, monkeypatch):
    client, _, _, _, options, _ = fixture(tmp_path, monkeypatch)
    proof=evaluate(options)
    assert record_batch_reconciliation(operation_db=options['operation_db'], evidence=proof)
    assert not record_batch_reconciliation(operation_db=options['operation_db'], evidence=proof)
    assert client.real_mutations == 1
    with sqlite3.connect(options['operation_db']) as db:
        record=db.execute('SELECT operation_id, sync_run_id, status FROM supplier_live_batch_reconciliations').fetchone()
        assert record==(options['operation_id'],76,'MATCH')
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("UPDATE supplier_live_batch_reconciliations SET status='MISMATCH'")
        with pytest.raises(sqlite3.DatabaseError):
            db.execute('DELETE FROM supplier_live_batch_reconciliations')


def test_bad_v1_quantity_fails(tmp_path, monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch,v1_quantities=(26,40))
    with pytest.raises(BatchReconciliationBlocked,match='V1 SKU'):
        evaluate(options)


def test_missing_v1_changes_fails(tmp_path, monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch,changes=False)
    with pytest.raises(BatchReconciliationBlocked,match='transition evidence'):
        evaluate(options)


def test_early_v1_sync_fails(tmp_path, monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch,old_time=True)
    with pytest.raises(BatchReconciliationBlocked,match='not started after'):
        evaluate(options)


def test_failed_sync_run_fails(tmp_path, monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch,sync_status='failed')
    with pytest.raises(BatchReconciliationBlocked,match='not completed'):
        evaluate(options)


def test_absent_run_fails(tmp_path, monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    options['sync_run_id']=75
    with pytest.raises(BatchReconciliationBlocked,match='not completed'):
        evaluate(options)


def test_unknown_shopify_response_never_matches(tmp_path, monkeypatch):
    _,_,_,_,options,attempt=fixture(tmp_path,monkeypatch,response='TIMEOUT_AFTER_APPLY')
    assert attempt.status is LiveAttemptStatus.UNKNOWN_REQUIRES_RECONCILIATION
    with pytest.raises(BatchReconciliationBlocked,match='acknowledgment'):
        evaluate(options)


def test_user_errors_never_match(tmp_path, monkeypatch):
    _,_,_,_,options,attempt=fixture(tmp_path,monkeypatch,response='ERRORS')
    assert attempt.status is LiveAttemptStatus.USER_ERRORS_REQUIRE_RECONCILIATION
    with pytest.raises(BatchReconciliationBlocked):
        evaluate(options)


def test_shopify_inventory_drift_after_v1_sync_fails(tmp_path,monkeypatch):
    client,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    client.levels['1002']=41
    with pytest.raises(BatchReconciliationBlocked,match='fresh Shopify'):
        evaluate(options)


def test_wrong_store_fails(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    options['expected_shop_id']='gid://shopify/Shop/999999'
    with pytest.raises(BatchReconciliationBlocked,match='store'):
        evaluate(options)


def test_changed_inventory_mapping_fails(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    with sqlite3.connect(options['v1_db']) as db:
        db.execute("UPDATE variants SET inventory_item_id='gid://shopify/InventoryItem/900000' WHERE shopify_variant_id='gid://shopify/ProductVariant/1'")
    with pytest.raises(BatchReconciliationBlocked,match='mapping'):
        evaluate(options)


def test_record_rejects_payload_tampering(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    proof=evaluate(options)
    from dataclasses import replace
    altered=replace(proof, evidence_sha256='0'*64)
    with pytest.raises(BatchReconciliationBlocked,match='checksum'):
        record_batch_reconciliation(operation_db=options['operation_db'], evidence=altered)


def test_cannot_record_different_sync_for_same_operation(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    proof=evaluate(options)
    record_batch_reconciliation(operation_db=options['operation_db'], evidence=proof)
    from dataclasses import replace
    altered=replace(proof, sync_run_id=77)
    with pytest.raises(BatchReconciliationBlocked):
        record_batch_reconciliation(operation_db=options['operation_db'], evidence=altered)


def test_live_source_db_read_only(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    proof=evaluate(options)
    record_batch_reconciliation(operation_db=options['operation_db'], evidence=proof)
    with sqlite3.connect(options['v1_db']) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='supplier_live_batch_reconciliations'").fetchone() is None


def test_absent_real_receipt_fails(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    with sqlite3.connect(options['operation_db']) as db:
        db.execute('DROP TRIGGER trg_supplier_real_receipts_no_delete')
        db.execute('DELETE FROM supplier_live_batch_real_receipts')
    with pytest.raises(BatchReconciliationBlocked,match='acknowledgment'):
        evaluate(options)


def test_bad_receipt_checksum_fails(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    with sqlite3.connect(options['operation_db']) as db:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("UPDATE supplier_live_batch_real_receipts SET receipt_sha256='0'")


def test_snapshot_journal_hash_verification_fails_when_corrupted(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    with sqlite3.connect(options['operation_db']) as db:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("UPDATE supplier_live_batch_dispatch_events SET event_hash='0'")


def test_missing_v1_database_fails(tmp_path,monkeypatch):
    _,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    options['v1_db']=tmp_path/'not_here.db'
    with pytest.raises(BatchReconciliationBlocked,match='not found'):
        evaluate(options)


def test_eventual_record_never_allows_new_batch_send(tmp_path,monkeypatch):
    client, sender, service, kw, archive=setup(tmp_path,result='ACK')
    monkeypatch.setenv('SUPPLIER_SYNC_LIVE_WRITES','true')
    assert sender.send_once(**kw).network_mutation_attempts==1
    # Repeating is prohibited by the existing executor, independent of V2.8C.
    assert sender.send_once(**kw).network_mutation_attempts==0
    assert client.real_mutations==1


def test_cli_read_only_preview_succeeds_without_writing(tmp_path,monkeypatch,capsys):
    from scripts import supplier_batch_live_reconcile as cli
    client,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(cli,'OPERATION_DATABASE',options['operation_db'])
    monkeypatch.setattr(cli,'DATABASE_PATH',options['v1_db'])
    monkeypatch.setattr(cli,'PINNED_SHOP',options['expected_shop_id'])
    monkeypatch.setattr(cli,'PINNED_DOMAIN',options['expected_shop_domain'])
    monkeypatch.setattr(cli,'build_client',lambda:client)
    assert cli.main(['--operation-id',options['operation_id'],'--v1-sync-run','76'])==0
    assert 'NOT WRITTEN (preview)' in capsys.readouterr().out
    with sqlite3.connect(options['operation_db']) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='supplier_live_batch_reconciliations'").fetchone() is None


def test_cli_record_then_idempotent(tmp_path,monkeypatch,capsys):
    from scripts import supplier_batch_live_reconcile as cli
    client,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(cli,'OPERATION_DATABASE',options['operation_db'])
    monkeypatch.setattr(cli,'DATABASE_PATH',options['v1_db'])
    monkeypatch.setattr(cli,'PINNED_SHOP',options['expected_shop_id'])
    monkeypatch.setattr(cli,'PINNED_DOMAIN',options['expected_shop_domain'])
    monkeypatch.setattr(cli,'build_client',lambda:client)
    args=['--operation-id',options['operation_id'],'--v1-sync-run','76','--record']
    assert cli.main(args)==0
    assert 'NEW MATCH' in capsys.readouterr().out
    assert cli.main(args)==0
    assert 'ALREADY MATCHED (IDEMPOTENT)' in capsys.readouterr().out
    assert client.real_mutations==1


def test_cli_blocks_on_diverged_shopify_without_writing(tmp_path,monkeypatch,capsys):
    from scripts import supplier_batch_live_reconcile as cli
    client,_,_,_,options,_=fixture(tmp_path,monkeypatch)
    client.levels['1001']=18
    monkeypatch.setattr(cli,'OPERATION_DATABASE',options['operation_db'])
    monkeypatch.setattr(cli,'DATABASE_PATH',options['v1_db'])
    monkeypatch.setattr(cli,'PINNED_SHOP',options['expected_shop_id'])
    monkeypatch.setattr(cli,'PINNED_DOMAIN',options['expected_shop_domain'])
    monkeypatch.setattr(cli,'build_client',lambda:client)
    assert cli.main(['--operation-id',options['operation_id'],'--v1-sync-run','76','--record'])==2
    assert 'BLOCKED' in capsys.readouterr().out
    with sqlite3.connect(options['operation_db']) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='supplier_live_batch_reconciliations'").fetchone() is None
