# This setting runs before the imports.
# The first four stop CrewAI sending usage data and traces; catch-rate sets the same four.
# The fifth stops it contacting PyPI to look for a newer version.

import os

os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("CREWAI_DISABLE_TRACKING", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
os.environ.setdefault("CREWAI_DISABLE_VERSION_CHECK", "true")

# CrewAI loads a .env file by itself when it is imported, searching the folders
# above its own code, and through the .venv link that includes this project.
# This stops it, so Azure settings are read only when asked for, with
# `uv run --env-file .env`.
os.environ.setdefault("PYTHON_DOTENV_DISABLED", "true")
