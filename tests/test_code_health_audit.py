import ast
from pathlib import Path
import subprocess

import pytest

from scripts.code_health_audit import audit, discover, metrics, safe_source, source_group


def write(root, path, text):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding='utf-8')
    return p


def test_scopes():
    assert source_group('tests/test_api.py') == 'tests'
    assert source_group('scripts/tool.py') == 'scripts'
    assert source_group('supplier/policy.py') == 'application'


def test_tree_ignores_generated(tmp_path):
    write(tmp_path, 'supplier/good.py', 'x = 1\n')
    for directory in ['.venv', '.git', 'data', 'logs', '__pycache__']:
        write(tmp_path, directory + '/bad.py', 'raise RuntimeError()')
    assert discover(tmp_path, True) == [Path('supplier/good.py')]


def test_never_executes_application(tmp_path):
    write(tmp_path, 'danger.py', 'raise RuntimeError("must not execute")\n')
    files, _, _, errors, skipped = audit(tmp_path, True)
    assert len(files) == 1 and not errors and not skipped


def test_decorated_class_and_nested_function():
    source = 'class C:\n    @decorator\n    def outer(self):\n        if True:\n            pass\n        def nested():\n            if False:\n                pass\n        return nested\n'
    functions, classes = metrics(ast.parse(source), 'demo.py')
    assert [(f.name, f.line, f.lines, f.decisions) for f in functions] == [
        ('C.outer', 2, 8, 1), ('C.outer.nested', 6, 3, 1)]
    assert classes[0].lines == 9


def test_async_and_boolean_decisions():
    f, _ = metrics(ast.parse('async def f(a,b):\n    if a and b:\n        return 1\n    return 0\n'), 'demo.py')
    assert f[0].decisions == 2


def test_exact_body_duplicates():
    body = '\n'.join('    value += 1' for _ in range(10))
    f, _ = metrics(ast.parse(f'def a(value):\n{body}\n    return value\n\ndef b(value):\n{body}\n    return value\n'), 'demo.py')
    assert f[0].digest and f[0].digest == f[1].digest


def test_short_function_not_duplicate_candidate():
    f, _ = metrics(ast.parse('def a():\n    return 1\n'), 'demo.py')
    assert f[0].digest == ''


def test_parse_error_does_not_echo_source(tmp_path):
    write(tmp_path, 'bad.py', 'PRIVATE_SENTINEL = (\n')
    files, _, _, errors, _ = audit(tmp_path, True)
    assert len(files) == 1 and len(errors) == 1
    assert 'PRIVATE_SENTINEL' not in errors[0]


def test_path_traversal_rejected(tmp_path):
    assert not safe_source(tmp_path.resolve(), Path('../outside.py'))
    assert not safe_source(tmp_path.resolve(), Path('data/test.py'))


def test_symlink_rejected(tmp_path):
    target = write(tmp_path, 'good.py', 'x = 1\n')
    link = tmp_path / 'link.py'
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip('Symlink creation not permitted on this platform')
    assert not safe_source(tmp_path.resolve(), Path('link.py'))


def test_git_tracked_scope(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    write(tmp_path, 'tracked.py', 'x = 1\n')
    write(tmp_path, 'untracked.py', 'x = 2\n')
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'tracked.py'], check=True)
    files, *_ = audit(tmp_path)
    assert [f.path for f in files] == ['tracked.py']


def test_missing_tracked_file_detected(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    p = write(tmp_path, 'tracked.py', 'x = 1\n')
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'tracked.py'], check=True)
    p.unlink()
    *_, skipped = audit(tmp_path)
    assert skipped == ['tracked.py']
