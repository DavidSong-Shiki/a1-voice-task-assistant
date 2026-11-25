import ast
import re
from pathlib import Path


def scan(source_text, filename):
    findings = []
    for node in ast.walk(ast.parse(source_text, filename=filename)):
        if not isinstance(node, ast.Call):
            continue
        if any(
            keyword.arg == 'encoding'
            and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is None)
            for keyword in node.keywords
        ):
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
        attribute_open = (
            isinstance(func, ast.Attribute)
            and func.attr == 'open'
            and not (isinstance(func.value, ast.Name) and func.value.id in ('os', 'io'))
        )
        tempfile_open = (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == 'tempfile'
            and func.attr in ('NamedTemporaryFile', 'TemporaryFile', 'SpooledTemporaryFile')
        )
        text_wrapper = (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == 'io'
            and func.attr == 'TextIOWrapper'
        )
        subprocess_text = (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == 'subprocess'
            and func.attr in ('run', 'Popen', 'check_output', 'check_call', 'call')
            and any(
                keyword.arg in ('text', 'universal_newlines')
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is True
                for keyword in node.keywords
            )
        )
        if text_wrapper or subprocess_text:
            findings.append((filename, node.lineno, ast.unparse(func)))
            continue
        if not (builtin_open or module_open or attribute_open or tempfile_open):
            continue
        if attribute_open or tempfile_open:
            mode = node.args[0] if node.args else ast.Constant(value='rb' if tempfile_open else 'r')
        else:
            mode = node.args[1] if len(node.args) > 1 else ast.Constant(value='r')
        for keyword in node.keywords:
            if keyword.arg == 'mode':
                mode = keyword.value
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and 'b' not in mode.value:
            if attribute_open and not re.fullmatch(r'[rwxa][+bt]{0,2}', mode.value):
                continue
            findings.append((filename, node.lineno, ast.unparse(func)))
    return sorted(findings, key=lambda finding: (finding[0], finding[1]))


def test_source_has_no_implicit_text_encoding():
    backend = Path(__file__).resolve().parents[1]
    paths = list(backend.glob('*.py'))
    for directory in ('src', 'tools', 'asr_windows'):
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


def test_scanner_flags_more_text_io_forms():
    source = '\n'.join([
        'import io,os,subprocess,tempfile',
        'from pathlib import Path',
        "Path('a').open('w')",
        "Path('a').open()",
        "Path('a').open(mode='r')",
        "open('a','w',encoding=None)",
        "tempfile.NamedTemporaryFile('w')",
        "tempfile.TemporaryFile(mode='w+')",
        'io.TextIOWrapper(b)',
        "subprocess.run(['x'],text=True)",
        "subprocess.check_output(['x'],universal_newlines=True)",
    ]) + '\n'
    findings = scan(source, 'more_implicit.py')
    assert len(findings) == 9
    assert [lineno for _, lineno, _ in findings] == [3, 4, 5, 6, 7, 8, 9, 10, 11]


def test_scanner_accepts_more_explicit_forms():
    source = '\n'.join([
        'import io,os,subprocess,tempfile,zipfile',
        'from pathlib import Path',
        "Path('a').open('rb')",
        "zipfile.ZipFile('z').open('[Content_Types].xml')",
        'Image.open(src)',
        'tempfile.NamedTemporaryFile()',
        "tempfile.NamedTemporaryFile('w',encoding='utf-8')",
        "io.TextIOWrapper(b,encoding='utf-8')",
        "subprocess.run(['x'],text=True,encoding='utf-8')",
        "subprocess.run(['x'],capture_output=True)",
    ]) + '\n'
    assert scan(source, 'more_explicit.py') == []
