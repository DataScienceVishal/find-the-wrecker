import atexit
import os
import shutil
import tempfile
from pathlib import Path

import httpx
import pytest

# The Azure settings and the live server's settings in a developer's shell.
SETTING_PREFIXES = ("AZURE_OPENAI_", "LLM_", "DEADPAN_", "LIVE_GAMES_", "STREAMING_")


def is_setting(name: str) -> bool:
    return name == "OPENAI_API_KEY" or name.startswith(SETTING_PREFIXES)


# Collection imports every test module before any fixture runs, and outside
# pytest-socket's reach, so the settings leave this process here, and with it
# any child process a test starts, as well as in no_llm_settings below.
for name in [name for name in os.environ if is_setting(name)]:
    del os.environ[name]

# CrewAI writes a key file and a probe file under HOME when it is imported, and
# the shared spend ledger defaults to ~/.azure-llm-spend.json, so the tests get
# a home of their own.
SANDBOX = Path(tempfile.mkdtemp(prefix="deadpan-tests-"))
(SANDBOX / "home").mkdir()
os.environ["HOME"] = str(SANDBOX / "home")
os.environ["CREWAI_STORAGE_DIR"] = str(SANDBOX / "crewai-storage")
atexit.register(shutil.rmtree, SANDBOX, ignore_errors=True)

# The package's __init__ switches off CrewAI's telemetry and .env loading,
# which has to happen before any test module imports CrewAI. helpers imports
# the package as well, so both come after HOME is moved.
from helpers import NetworkCallInTest

import deadpan  # noqa: F401


@pytest.fixture(autouse=True)
def no_llm_settings(monkeypatch):
    # A test that set one of these without monkeypatch would leave it for the
    # next test; this takes it away again.
    for name in list(os.environ):
        if is_setting(name):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def no_http_requests(monkeypatch):
    # pytest-socket's error is an Exception, which the OpenAI SDK retries and
    # turns into an APIConnectionError, and the adapter into a ProviderError, so
    # a forgotten stand-in would look like Azure failing. NetworkCallInTest is a
    # BaseException and gets past the SDK and CrewAI to fail the test.
    def refuse(self, request):
        raise NetworkCallInTest(f"a test sent {request.method} {request.url}")

    async def refuse_async(self, request):
        raise NetworkCallInTest(f"a test sent {request.method} {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async)
