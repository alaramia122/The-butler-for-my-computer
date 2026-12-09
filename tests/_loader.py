"""Load the hyphen-named plugin dir as package 'fs_butler' for tests."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def ensure():
    if "fs_butler" in sys.modules:
        return sys.modules["fs_butler"]
    spec = importlib.util.spec_from_file_location(
        "fs_butler", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fs_butler"] = mod
    spec.loader.exec_module(mod)
    return mod
