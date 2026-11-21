import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

SANDBOX = Path(tempfile.mkdtemp(prefix="deadpan-tests-"))
(SANDBOX / "home").mkdir()
os.environ["HOME"] = str(SANDBOX / "home")
os.environ["CREWAI_STORAGE_DIR"] = str(SANDBOX / "crewai-storage")
atexit.register(shutil.rmtree, SANDBOX, ignore_errors=True)

import deadpan  # noqa: F401


@pytest.fixture(autouse=True)
def no_api_keys(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
