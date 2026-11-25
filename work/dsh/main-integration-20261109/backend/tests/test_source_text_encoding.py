import ast
from pathlib import Path


def scan(source_text, filename):
    findings = []
    for node in ast.walk(ast.parse(source_text, filename=filename)):
        if not isinstance(node, ast.Call):
            continue
        if any(keyword.arg == 'encoding' for keyword in node.keywords):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in ('read_text', 'write_text'):
            findings.append((filename, node.lineno, ast.unparse(func)))
            continue
        builtin_open = isinstance(func, ast.Name) and func.id == 'open'
        module_open = (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and (func.value.id, func.attr) in (('io', 'open'), ('os', 'fdopen'))
        )
        if not (builtin_open or module_open):
            continue
        mode = node.args[1] if len(node.args) > 1 else ast.Constant(value='r')
        for keyword in node.keywords:
            if keyword.arg == 'mode':
                mode = keyword.value
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and 'b' not in mode.value:
            findings.append((filename, node.lineno, ast.unparse(func)))
    return sorted(findings, key=lambda finding: (finding[0], finding[1]))


def test_source_has_no_implicit_text_encoding():
    backend = Path(__file__).resolve().parents[1]
    paths = list(backend.glob('*.py'))
    for directory in ('src', 'tools'):
        paths.extend((backend / directory).rglob('*.py'))
    findings = []
    for path in sorted(paths):
        relative = path.relative_to(backend)
        if any(part in ('vendor', 'tests', '__pycache__') for part in relative.parts):
            continue
        findings.extend(scan(path.read_text(encoding='utf-8'), str(relative)))
    assert not findings, '\n'.join(f'{filename}:{lineno}: {call}' for filename, lineno, call in findings)


def test_scanner_flags_implicit_text_io():
    source = "from pathlib import Path\nimport os\nPath('a').read_text()\nPath('a').write_text('x')\nopen('a','w')\nopen('a')\nos.fdopen(3)\nos.fdopen(3,'a')\n"
    findings = scan(source, 'implicit.py')
    assert len(findings) == 6
    assert [lineno for _, lineno, _ in findings] == [3, 4, 5, 6, 7, 8]


def test_scanner_accepts_explicit_and_binary():
    source = "import os,zipfile\nopen('a','rb')\nopen('a','w',encoding='utf-8')\nos.fdopen(3,'r+b' if X else 'rb')\nos.fdopen(3,'wb')\nzipfile.ZipFile('z').open('n')\nos.open('a',0)\nPath('a').read_text(encoding='utf-8')\n"
    assert scan(source, 'explicit.py') == []
