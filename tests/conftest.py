import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# CrewAI writes a key file and a probe file under HOME when it is imported, and
# the shared spend ledger defaults to ~/.azure-llm-spend.json, so the tests get
# a home of their own.
SANDBOX = Path(tempfile.mkdtemp(prefix="deadpan-tests-"))
(SANDBOX / "home").mkdir()
os.environ["HOME"] = str(SANDBOX / "home")
os.environ["CREWAI_STORAGE_DIR"] = str(SANDBOX / "crewai-storage")
atexit.register(shutil.rmtree, SANDBOX, ignore_errors=True)

# Its __init__ switches off CrewAI's telemetry and .env loading, which has to
# happen before any test module imports CrewAI.
import deadpan  # noqa: F401


@pytest.fixture(autouse=True)
def no_llm_settings(monkeypatch):
    # No test may depend on, or reach, the Azure settings or the live server's
    # settings in a developer's shell.
    prefixes = ("AZURE_OPENAI_", "LLM_", "DEADPAN_", "LIVE_GAMES_", "STREAMING_HOURS")
    for name in list(os.environ):
        if name == "OPENAI_API_KEY" or name.startswith(prefixes):
            monkeypatch.delenv(name)
