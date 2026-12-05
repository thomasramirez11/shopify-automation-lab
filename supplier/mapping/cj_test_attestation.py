"""V2.8D/9: operator-attested CJ -> Shopify TEST draft identity record.

This is evidence of a human's declared relationship, NOT an active supplier
mapping, live inventory ownership grant, supplier stock source, or permission
for Shopify mutations. Never export these records to the active mapping loader.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from supplier.mapping.cj_shopify_review import (
    CJShopifyCandidateReport, MappingReviewStatus, V1VariantSnapshot,
)
from supplier.mapping.models import SHOPIFY_VARIANT_GID_PATTERN

_ID = re.compile(r"[A-Za-z0-9_-]{4,200}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_SHOP_ID = re.compile(r"gid://shopify/Shop/[1-9][0-9]*\Z")
_ITEM_ID = re.compile(r"gid://shopify/InventoryItem/[1-9][0-9]*\Z")
_KIND = "OPERATOR_ATTESTED_TEST_DRAFT_ONLY"


class DraftMappingAttestationError(ValueError):
    """Sanitized failure in the isolated mapping test registry."""


@dataclass(frozen=True)
class DraftTestEvidence:
    schema_version: int
    kind: str
    supplier_code: str
    cj_pid: str
    cj_vid: str
    cj_sku: str
    cj_name: str
    shop_id: str
    shop_domain: str
    shopify_variant_id: str
    shopify_inventory_item_id: str
    shopify_sku: str
    shopify_product_title: str
    shopify_product_status: str
    v1_sync_run: int
    v1_sync_completed_at: str
    v1_variant_synced_at: str
    inventory_authority: str
    active_for_supplier_sync: bool
    shopify_write_authorized: bool


def _canonical(evidence: DraftTestEvidence) -> str:
    return json.dumps(asdict(evidence), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def fingerprint(evidence: DraftTestEvidence) -> str:
    return hashlib.sha256(_canonical(evidence).encode("utf-8")).hexdigest()


def create_draft_test_evidence(
    *, report: CJShopifyCandidateReport, snapshot: V1VariantSnapshot,
    shop_domain: str,
) -> DraftTestEvidence:
    """Require an independently verified Draft candidate and V1 ID details."""
    if (report.status != MappingReviewStatus.DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW
            or report.shopify_product_status != "DRAFT" or not report.sku_exact
            or not report.shopify_variant_id or not report.shopify_sku
            or report.shopify_sku != report.cj_sku
            or report.v1_sync_run != snapshot.sync_run
            or report.mapping_verified or report.inventory_ownership_verified
            or report.shopify_write_authorized or report.shopify_target_quantity is not None):
        raise DraftMappingAttestationError("Candidate is not a safe unapproved Draft review")
    if (type(report.shop_id) is not str or not _SHOP_ID.fullmatch(report.shop_id)
            or type(shop_domain) is not str or not re.fullmatch(r"[a-z0-9-]+\.myshopify\.com", shop_domain)
            or type(report.cj_pid) is not str or not _ID.fullmatch(report.cj_pid)
            or type(report.cj_vid) is not str or not _ID.fullmatch(report.cj_vid)
            or not SHOPIFY_VARIANT_GID_PATTERN.fullmatch(report.shopify_variant_id)):
        raise DraftMappingAttestationError("Candidate identifiers are invalid")
    candidates = [v for v in snapshot.variants if v.variant_id == report.shopify_variant_id]
    if (len(candidates) != 1 or candidates[0].sku != report.cj_sku
            or sum(1 for v in snapshot.variants if v.sku == report.cj_sku) != 1):
        raise DraftMappingAttestationError("V1 candidate identity is missing or ambiguous")
    variant = candidates[0]
    if not variant.inventory_item_id or not _ITEM_ID.fullmatch(variant.inventory_item_id):
        raise DraftMappingAttestationError("V1 inventory item identity is missing")
    if not report.shopify_product_title or not report.cj_name:
        raise DraftMappingAttestationError("Candidate titles are missing")
    return DraftTestEvidence(
        schema_version=1, kind=_KIND, supplier_code="cj",
        cj_pid=report.cj_pid, cj_vid=report.cj_vid,
        cj_sku=report.cj_sku, cj_name=report.cj_name,
        shop_id=report.shop_id, shop_domain=shop_domain,
        shopify_variant_id=variant.variant_id,
        shopify_inventory_item_id=variant.inventory_item_id,
        shopify_sku=report.shopify_sku,
        shopify_product_title=report.shopify_product_title,
        shopify_product_status="DRAFT",
        v1_sync_run=snapshot.sync_run,
        v1_sync_completed_at=snapshot.completed_at,
        v1_variant_synced_at=variant.synced_at,
        inventory_authority="UNVERIFIED", active_for_supplier_sync=False,
        shopify_write_authorized=False,
    )


@dataclass(frozen=True)
class StoredDraftTestMapping:
    evidence: DraftTestEvidence
    evidence_sha256: str
    attested_at_utc: str


def _load_rows(db: sqlite3.Connection) -> list[sqlite3.Row]:
    try:
        rows = db.execute("SELECT evidence_json, evidence_sha256, attested_at_utc FROM cj_test_mapping_attestations ORDER BY id").fetchall()
    except sqlite3.Error:
        raise DraftMappingAttestationError("Attestation registry schema is unreadable") from None
    return rows


def _validate_row(row: sqlite3.Row) -> StoredDraftTestMapping:
    try:
        evidence_data = json.loads(row["evidence_json"])
        evidence = DraftTestEvidence(**evidence_data)
        digest = row["evidence_sha256"]
        if (type(digest) is not str or not _SHA.fullmatch(digest)
                or digest != fingerprint(evidence)
                or evidence.schema_version != 1 or evidence.kind != _KIND
                or evidence.shopify_product_status != "DRAFT"
                or evidence.supplier_code != "cj"
                or evidence.inventory_authority != "UNVERIFIED"
                or evidence.active_for_supplier_sync is not False
                or evidence.shopify_write_authorized is not False):
            raise ValueError("Invalid integrity evidence")
        return StoredDraftTestMapping(evidence, digest, row["attested_at_utc"])
    except (TypeError, ValueError, KeyError):
        raise DraftMappingAttestationError("Attestation registry integrity check failed") from None


def read_test_attestations(db_path: str | Path) -> tuple[StoredDraftTestMapping, ...]:
    """Read the isolated registry without creating an empty DB file."""
    path = Path(db_path)
    if not path.is_file():
        return ()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            return tuple(_validate_row(r) for r in _load_rows(db))
    except sqlite3.Error:
        raise DraftMappingAttestationError("Attestation registry read failed") from None


def _stable_key(e: DraftTestEvidence) -> tuple[str, ...]:
    return (e.shop_id, e.shop_domain, e.cj_pid, e.cj_vid, e.cj_sku,
            e.shopify_variant_id, e.shopify_inventory_item_id, e.shopify_sku)


def _lookup_existing(new: DraftTestEvidence, existing: tuple[StoredDraftTestMapping, ...]) -> str:
    """Avoid conflicts and duplicate records even when a later V1 sync has run."""
    for stored in existing:
        old = stored.evidence
        if old.shop_id != new.shop_id:
            continue
        if (old.shopify_variant_id == new.shopify_variant_id
                or old.cj_vid == new.cj_vid
                or old.cj_sku == new.cj_sku
                or old.shopify_inventory_item_id == new.shopify_inventory_item_id):
            if _stable_key(old) == _stable_key(new):
                return "ALREADY_RECORDED"
            raise DraftMappingAttestationError("Existing test mapping conflicts with the candidate")
    return "NEW"


def preview_test_attestation(
    *, evidence: DraftTestEvidence, db_path: str | Path
) -> tuple[str, str]:
    existing = read_test_attestations(db_path)
    return _lookup_existing(evidence, existing), fingerprint(evidence)


def record_test_attestation(
    *, evidence: DraftTestEvidence, db_path: str | Path,
    approved_sha256: str, operator_asserted_same_test_product: bool,
) -> Literal["NEW", "ALREADY_RECORDED"]:
    """Only local SQLite is written; never activate mapping or access Shopify."""
    if (type(operator_asserted_same_test_product) is not bool
            or not operator_asserted_same_test_product):
        raise DraftMappingAttestationError("Operator test-product identity assertion is required")
    if (type(approved_sha256) is not str or not _SHA.fullmatch(approved_sha256)
            or approved_sha256 != fingerprint(evidence)):
        raise DraftMappingAttestationError("Operator fingerprint did not match fresh review")
    path = Path(db_path)
    # Never follow symlinks for the registry (which could target the V1 DB).
    if path.is_symlink():
        raise DraftMappingAttestationError("Registry must not be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("""CREATE TABLE IF NOT EXISTS cj_test_mapping_attestations (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  evidence_json TEXT NOT NULL,
                  evidence_sha256 TEXT NOT NULL UNIQUE,
                  attested_at_utc TEXT NOT NULL
                )""")
                existing = tuple(_validate_row(row) for row in _load_rows(db))
                result = _lookup_existing(evidence, existing)
                if result == "NEW":
                    db.execute(
                        "INSERT INTO cj_test_mapping_attestations(evidence_json,evidence_sha256,attested_at_utc) VALUES(?,?,?)",
                        (_canonical(evidence), fingerprint(evidence),
                         datetime.now(timezone.utc).isoformat()),
                    )
                db.execute("COMMIT")
                return result
            except Exception:
                db.execute("ROLLBACK")
                raise
    except sqlite3.Error:
        raise DraftMappingAttestationError("Local test mapping registry write failed") from None
