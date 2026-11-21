import os
from pathlib import Path

EXPECTED = {
    "OTEL_SDK_DISABLED": "true",
    "CREWAI_DISABLE_TELEMETRY": "true",
    "CREWAI_DISABLE_TRACKING": "true",
    "CREWAI_TRACING_ENABLED": "false",
    "CREWAI_DISABLE_VERSION_CHECK": "true",
    "PYTHON_DOTENV_DISABLED": "true",
}


def test_home_is_the_sandbox():
    assert Path.home().parent.name.startswith("deadpan-tests-")


def test_telemetry_is_off():
    for name, value in EXPECTED.items():
        assert os.environ.get(name) == value, name
