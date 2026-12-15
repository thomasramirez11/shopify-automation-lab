"""Test filename-only audit with temporary Git repositories, never the real repo."""
import shutil
import subprocess
from pathlib import Path

import pytest
from scripts.security_release_audit import audit, sensitive_path


@pytest.mark.parametrize('name', ['.env', 'nested/.env.local', 'data/a.db-wal',
                                 'data/a.sqlite3', 'logs/run.txt', 'private.pem', 'x.p12'])
def test_sensitive_path(name):
    assert sensitive_path(name)


@pytest.mark.parametrize('name', ['.env.example', 'shopify/client.py', 'docs/README.md'])
def test_ordinary_path(name):
    assert not sensitive_path(name)


@pytest.fixture
def repository(tmp_path):
    if not shutil.which('git'):
        pytest.skip('Git unavailable')
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True, capture_output=True)
    shutil.copyfile(Path(__file__).resolve().parents[1]/'.gitignore', tmp_path/'.gitignore')
    return tmp_path


def test_clean_ignore_rules(repository):
    assert audit(repository) == (0, 0)


def test_tracked_sensitive_path_is_detected(repository):
    (repository/'.env').write_text('TEST_ONLY=not-a-real-secret')
    subprocess.run(['git', 'add', '-f', '.env'], cwd=repository, check=True, capture_output=True)
    assert audit(repository) == (1, 0)


def test_missing_ignore_rules_are_detected(repository):
    (repository/'.gitignore').write_text('')
    assert audit(repository)[1] > 0
