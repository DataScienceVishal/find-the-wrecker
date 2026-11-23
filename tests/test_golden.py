import sys
from pathlib import Path

import pytest

from deadpan import evaluate, review

TESTS = Path(__file__).parent
PILOT = TESTS.parent / "transcripts" / "pilot"


# The README's claim counts and re-vote table come from these two outputs, so
# any change to either fails here. After a deliberate change, write them again and say why in the
# commit message:
#   uv run truth transcripts/pilot/*.json > tests/golden/truth-pilot.txt
#   uv run evaluate transcripts/pilot/*.json > tests/golden/evaluate-pilot.txt
@pytest.mark.parametrize(
    ("command", "golden"),
    [(review.truth, "truth-pilot.txt"), (evaluate.main, "evaluate-pilot.txt")],
)
def test_the_pilot_output_is_exactly_its_golden_file(
    command, golden, monkeypatch, capsys
):
    # Sorted as the shell sorts transcripts/pilot/*.json.
    paths = [str(path) for path in sorted(PILOT.glob("*.json"))]
    monkeypatch.setattr(sys, "argv", [golden, *paths])
    command()
    expected = (TESTS / "golden" / golden).read_text(encoding="utf-8")
    assert capsys.readouterr().out == expected
