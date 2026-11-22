# Set in the package's __init__, so they are in place before any module here
# imports crewai. The first four stop CrewAI sending usage data and traces.
# The fifth stops it asking PyPI for a newer version.

import os

os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("CREWAI_DISABLE_TRACKING", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
os.environ.setdefault("CREWAI_DISABLE_VERSION_CHECK", "true")

# CrewAI loads a .env file by itself when it is imported, searching upward
# from its own code. That code sits under .venv inside this project, so the
# search finds this project's .env. This stops it, so Azure settings are read
# only when asked for, with `uv run --env-file .env`.
os.environ.setdefault("PYTHON_DOTENV_DISABLED", "true")
