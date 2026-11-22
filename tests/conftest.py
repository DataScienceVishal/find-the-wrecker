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
# So that CrewAI does not load the project's .env when it is imported.
os.environ["PYTHON_DOTENV_DISABLED"] = "true"
atexit.register(shutil.rmtree, SANDBOX, ignore_errors=True)

import deadpan  # noqa: F401


@pytest.fixture(autouse=True)
def no_llm_settings(monkeypatch):
    # No test may depend on, or reach, the Azure settings or the live server's
    # settings in a developer's shell.
    prefixes = ("AZURE_OPENAI_", "LLM_", "DEADPAN_", "LIVE_GAMES_", "STREAMING_HOURS")
    for name in list(os.environ):
        if name == "OPENAI_API_KEY" or name.startswith(prefixes):
            monkeypatch.delenv(name)
