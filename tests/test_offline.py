"""The suite makes no call to Azure. pytest-socket blocks sockets inside a
test, but the OpenAI SDK catches the error it raises, so a test that built a
real AzureProvider by mistake would see an ordinary ProviderError, the game
would treat it as Azure failing, and the test could pass. Collection also runs
outside pytest-socket's reach, before any fixture. These check the two guards
in conftest.py that close those gaps."""

import os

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
