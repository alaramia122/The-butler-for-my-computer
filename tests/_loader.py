"""Load the hyphen-named plugin dir as package 'fs_butler' for tests."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Mirror run.py: Windows pipes default to the ANSI code page; job/report
# prints contain Russian + emoji. Tests call jobs.run directly (bypassing
# run.py), so the harness sets up the same UTF-8 streams.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def ensure():
    if "fs_butler" in sys.modules:
        return sys.modules["fs_butler"]
    spec = importlib.util.spec_from_file_location(
        "fs_butler", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fs_butler"] = mod
    spec.loader.exec_module(mod)
    return mod
