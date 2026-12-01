"""Test modules (no model inside) and test data live here, not in the program. Every test sees them next to
the program's own modules, in one folder, so a test never runs a real model by accident."""
import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
SIMULATE = FIXTURES / ".simulate"          # what the test modules should do wrong in their next job
os.environ["ADDMIXER_DUMMY_SIMULATE"] = str(SIMULATE)


@pytest.fixture(autouse=True)
def test_modules(tmp_path, monkeypatch):
    from addmixer import config
    SIMULATE.unlink(missing_ok=True)
    folder = tmp_path / "all_modules"
    folder.mkdir()
    for source in (FIXTURES / "modules", config.BUILTIN_MODULES_DIR):
        for module in source.iterdir():
            (folder / module.name).symlink_to(module, target_is_directory=True)
    monkeypatch.setattr(config, "BUILTIN_MODULES_DIR", folder)
    yield
    SIMULATE.unlink(missing_ok=True)
