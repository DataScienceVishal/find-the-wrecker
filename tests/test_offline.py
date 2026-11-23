"""The two guards in conftest.py that keep the suite away from Azure: no
request through httpx's real transport, and no Azure setting at collection."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import NetworkCallInTest

from deadpan.llm.adapter import AzureProvider, Message, Settings
from deadpan.llm.budget import SpendLedger

# Read while this module is imported, during collection.
AZURE_AT_IMPORT = sorted(name for name in os.environ if name.startswith("AZURE_OPENAI_"))


def test_a_real_provider_built_by_mistake_fails_the_test(tmp_path):
    settings = Settings(endpoint="https://127.0.0.1:9/", api_key="not-a-key", max_retries=0)
    provider = AzureProvider(settings, SpendLedger(path=tmp_path / "ledger.json"))
    with pytest.raises(NetworkCallInTest, match="127.0.0.1"):
        provider.complete([Message("user", "hi")], max_output_tokens=5)


def test_no_azure_setting_from_the_shell_reaches_collection():
    assert AZURE_AT_IMPORT == []


def test_the_collection_guard_holds_when_a_setting_is_exported():
    # Nothing is exported in CI, so the test above passes there with or without
    # the guard. A child run with a setting exported fails without it.
    env = {**os.environ, "AZURE_OPENAI_ENDPOINT": "https://127.0.0.1:9/"}
    child = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-p", "no:cacheprovider",
            f"{Path(__file__).name}::test_no_azure_setting_from_the_shell_reaches_collection",
        ],
        cwd=Path(__file__).parent,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert child.returncode == 0, child.stdout[-1500:]
