"""The package layout (docs/spec/P1-package.md): the collector stays importable on a server that has only the
standard library, and the deployed entry point keeps its path."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCREEN_ONLY = ("fastapi", "starlette", "uvicorn", "textual", "websockets", "pydantic")


def test_importing_the_collector_loads_no_screen_dependency():
    code = ("import sys, alm.collector, alm.feed; alm.feed.all_feeds(); "
            f"print(sorted(m for m in sys.modules if m.split('.')[0] in {SCREEN_ONLY!r}))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_the_package_init_imports_nothing():
    src = open(os.path.join(ROOT, "alm", "__init__.py")).read()
    assert "import " not in src.replace('"""', "").split("must import nothing")[-1]


def test_the_deployed_collector_path_still_runs():
    # screens run `python3 ~/alm-collector/alm_collector.py stream ...` over ssh; the shim must keep answering
    out = subprocess.run([sys.executable, os.path.join(ROOT, "alm_collector.py"), "--help"],
                         capture_output=True, text=True, check=True)
    assert "stream" in out.stdout


def test_what_the_collector_imports_parses_as_python_3_10():
    # Collector hosts may have only Python 3.10. No 3.10 interpreter is needed for this check: ast's
    # feature_version rejects newer syntax. Library additions (tomllib) are checked by name.
    import ast
    code = "import sys, alm.collector, alm.feed; alm.feed.all_feeds(); print(' '.join(sorted(m for m in sys.modules if m == 'alm' or m.startswith('alm.'))))"
    mods = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    assert "alm.collector" in mods
    for m in mods:
        base = os.path.join(ROOT, *m.split("."))
        path = os.path.join(base, "__init__.py") if os.path.isdir(base) else base + ".py"
        src = open(path).read()
        tree = ast.parse(src, filename=path, feature_version=(3, 10))
        # tomllib is 3.11+: allowed only where it is never reached on a collector (inside a function, or a
        # try that handles ImportError), never as a module-level import
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        names = {a.name for n in top for a in getattr(n, "names", [])} | {getattr(n, "module", None) for n in top}
        assert "tomllib" not in names, f"{path} imports tomllib at module level (Python 3.11+)"
