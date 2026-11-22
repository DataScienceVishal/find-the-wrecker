"""llm/adapter.py calls itself the only place in the repo that talks to an LLM.
This checks the part of that claim the source can show: openai is imported
there and in no other file of the package.

Importing the package could not show it. CrewAI imports openai for itself, so
sys.modules holds it whichever of our files asked. A CrewAI client built in
place of AdapterLLM would also go around the adapter, and nothing here looks
for one.
"""

import ast
from pathlib import Path

PACKAGE = Path(__file__).parent.parent / "src" / "deadpan"


def lines_importing_openai(path):
    """Every `import openai...` and `from openai... import` in the file, nested
    ones included, by line number."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        if any(name == "openai" or name.startswith("openai.") for name in names):
            lines.append(node.lineno)
    return sorted(lines)


def test_the_scan_sees_both_forms_of_import(tmp_path):
    # The scan of the package can only fail on the forms the package happens to
    # hold, so each form gets a file made for it here.
    stray = tmp_path / "stray.py"
    stray.write_text(
        "import os, openai.types\n"
        "def call():\n"
        "    from openai import OpenAI\n"
        "from openai_compat import client\n",
        encoding="utf-8",
    )
    assert lines_importing_openai(stray) == [1, 3]


def test_only_the_adapter_imports_openai():
    importers = {
        path.relative_to(PACKAGE).as_posix(): lines
        for path in sorted(PACKAGE.rglob("*.py"))
        if (lines := lines_importing_openai(path))
    }
    # Finding the adapter's own import is what shows the scan read the package.
    # Pointed at a folder that had moved, it would find nothing and pass.
    assert importers.pop("llm/adapter.py", None), "no openai import in llm/adapter.py"
    assert importers == {}
