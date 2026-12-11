"""Read-only static size and complexity review; never import application code."""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
import subprocess
import tokenize


EXCLUDED = {'.git', '.venv', 'venv', '__pycache__', '.pytest_cache',
            '.mypy_cache', '.ruff_cache', '.idea', '.vscode', 'data',
            'logs', 'build', 'dist', 'node_modules'}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class Finding:
    path: str
    name: str
    line: int
    lines: int
    decisions: int = 0
    digest: str = ''


def source_group(path: str) -> str:
    parts = Path(path).parts
    if parts[0] == 'tests' or Path(path).name.startswith('test_'):
        return 'tests'
    return 'scripts' if parts[0] == 'scripts' else 'application'


def safe_source(root: Path, relative: Path) -> bool:
    """Reject generated paths, traversal, symlinks and directory junctions."""
    if relative.is_absolute() or '..' in relative.parts or any(
        part in EXCLUDED for part in relative.parts
    ) or relative.suffix != '.py':
        return False
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            return False
    return path.is_file() and path.resolve().is_relative_to(root)


def discover(root: Path, tree: bool = False) -> list[Path]:
    """Prefer Git-tracked Python files; tree mode is for exported snapshots."""
    if tree:
        paths = []
        for directory, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDED
                             and not (Path(directory) / d).is_symlink()
                             and not getattr(Path(directory) / d, 'is_junction', lambda: False)())
            paths.extend((Path(directory) / f).relative_to(root)
                         for f in files if f.endswith('.py'))
    else:
        result = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--', '*.py'],
                                check=True, capture_output=True)
        paths = [Path(os.fsdecode(p)) for p in result.stdout.split(b'\0') if p]
    return sorted(set(paths), key=lambda p: p.as_posix())


class DecisionCounter(ast.NodeVisitor):
    """Approximate branch pressure, not formal cyclomatic complexity."""
    def __init__(self):
        self.count = 0

    def visit(self, node):
        if isinstance(node, (*FUNCTIONS, ast.ClassDef, ast.Lambda)):
            return  # nested scopes get their own findings (lambdas omitted)
        if isinstance(node, (ast.If, ast.IfExp, ast.For, ast.AsyncFor,
                             ast.While, ast.ExceptHandler)):
            self.count += 1
        elif isinstance(node, ast.BoolOp):
            self.count += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            self.count += 1 + len(node.ifs)
        elif isinstance(node, ast.Match):
            self.count += max(0, len(node.cases) - 1)
            self.count += sum(case.guard is not None for case in node.cases)
        super().visit(node)


def metrics(tree: ast.AST, path: str) -> tuple[list[Finding], list[Finding]]:
    funcs, classes = [], []

    def walk(node, parents=()):
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            name = '.'.join((*parents, node.name))
            start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            span = node.end_lineno - start + 1
            if isinstance(node, FUNCTIONS):
                counter = DecisionCounter()
                for stmt in node.body:
                    counter.visit(stmt)
                # Exact AST body matches only; ignore short functions and docstrings.
                body = node.body
                if ast.get_docstring(node, clean=False) is not None:
                    body = body[1:]
                digest = ''
                if span >= 10 and len(list(ast.walk(ast.Module(body=body, type_ignores=[])))) >= 30:
                    digest = sha256(ast.dump(ast.Module(body=body, type_ignores=[]),
                                             include_attributes=False).encode()).hexdigest()
                funcs.append(Finding(path, name, start, span, counter.count, digest))
            else:
                classes.append(Finding(path, name, start, span))
            parents = (*parents, node.name)
        for child in ast.iter_child_nodes(node):
            walk(child, parents)

    walk(tree)
    return funcs, classes


def audit(root: Path, tree: bool = False):
    root = root.resolve()
    files, funcs, classes, errors, skipped = [], [], [], [], []
    for rel in discover(root, tree):
        name = rel.as_posix()
        if not safe_source(root, rel):
            skipped.append(name)
            continue
        try:
            with tokenize.open(root / rel) as handle:
                source = handle.read()
            files.append(Finding(name, '', 1, len(source.splitlines())))
            parsed = ast.parse(source, filename=name)
            f, c = metrics(parsed, name)
            funcs.extend(f)
            classes.extend(c)
        except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError) as exc:
            # Do not print source text or exception messages that may contain it.
            errors.append(f'{name}:{getattr(exc, "lineno", None) or "?"} {type(exc).__name__}')
    return files, funcs, classes, errors, skipped


def report(results, args):
    files, funcs, classes, errors, skipped = results
    print('SHOPIFY AUTOMATION LAB — V2.9 CODE HEALTH AUDIT')
    print('STATIC ONLY | NO APPLICATION IMPORTS | NO API CALLS | NO DATABASE ACCESS')
    print('SCOPE:', 'source tree' if args.tree else 'Git-tracked Python paths, working-tree contents')
    for group in ('application', 'scripts', 'tests'):
        subset = [f for f in files if source_group(f.path) == group]
        print(f'{group.upper()}: {len(subset)} files | {sum(f.lines for f in subset)} physical lines')
    print(f'TOTAL: {len(files)} files | {sum(f.lines for f in files)} physical lines | {len(funcs)} functions | {len(classes)} classes')
    print(f'PARSE/READ ERRORS: {len(errors)} | EXCLUDED/UNSAFE/MISSING PATHS: {len(skipped)}')
    for value in errors + skipped:
        print('REVIEW:', value)

    def section(title, rows, key, limit, marked):
        print('\n' + title + f' (flagged {sum(map(marked, rows))}/{len(rows)})')
        for row in sorted(rows, key=lambda f: (-key(f), f.path, f.line, f.name))[:limit]:
            flag = ' | REVIEW' if marked(row) else ''
            print(f'{row.lines:5} lines | decisions={row.decisions:3} | {row.path}:{row.line} {row.name}{flag}'.rstrip())

    for group in ('application', 'scripts', 'tests'):
        subset = lambda rows: [f for f in rows if source_group(f.path) == group]
        section(f'{group.upper()} — LARGEST FILES', subset(files), lambda f: f.lines, args.top, lambda f: f.lines >= args.file_lines)
        section(f'{group.upper()} — LONGEST FUNCTIONS', subset(funcs), lambda f: f.lines, args.top, lambda f: f.lines >= args.function_lines)
        section(f'{group.upper()} — MOST BRANCHES', subset(funcs), lambda f: f.decisions, args.top, lambda f: f.decisions >= args.decisions)
        section(f'{group.upper()} — LARGEST CLASSES', subset(classes), lambda f: f.lines, args.top, lambda f: f.lines >= args.class_lines)
    duplicates = defaultdict(list)
    for f in funcs:
        if f.digest and source_group(f.path) != 'tests':
            duplicates[f.digest].append(f)
    groups = [g for g in duplicates.values() if len(g) > 1]
    print(f'\nEXACT AST FUNCTION-BODY DUPLICATE GROUPS (non-test): {len(groups)}')
    for group in sorted(groups, key=lambda g: (-len(g), g[0].path, g[0].line))[:args.top]:
        print('  ' + ' | '.join(f'{f.path}:{f.line} {f.name}' for f in group))
    print('\nThresholds are review heuristics, not quality grades. Physical spans include comments/blank lines.')
    print('Decision counts are approximate; duplicate matches can be intentional and do not cover all duplication.')
    print('Use the existing architecture_audit.py for dependency checks; review security-sensitive paths manually.')
    print('STATUS:', 'INCOMPLETE — REVIEW ERRORS/SKIPS' if errors or skipped or not files else 'STATIC SCAN COMPLETE — MANUAL REVIEW REQUIRED')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    p.add_argument('--tree', action='store_true', help='Scan exported source tree instead of Git-tracked files')
    for flag, default in [('top', 12), ('file-lines', 500), ('function-lines', 60), ('class-lines', 250), ('decisions', 12)]:
        p.add_argument('--' + flag, type=int, default=default)
    args = p.parse_args()
    if any(getattr(args, name) < 1 for name in ('top', 'file_lines', 'function_lines', 'class_lines', 'decisions')):
        p.error('Thresholds and --top must be positive')
    if not args.root.is_dir():
        p.error('Project root must be an existing directory')
    try:
        results = audit(args.root, args.tree)
    except (OSError, subprocess.CalledProcessError):
        p.error('Source discovery failed; run at the repository root or explicitly use --tree for an export')
    report(results, args)
    return 1 if results[3] or results[4] or not results[0] else 0


if __name__ == '__main__':
    raise SystemExit(main())
