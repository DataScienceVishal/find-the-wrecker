"""A hard cap on Azure spend, checked before every request.

The ledger file lives outside this repo, at ~/.azure-llm-spend.json unless
LLM_SPEND_LEDGER moves it, because one 30 USD cap covers every repo that uses
this Azure resource and each of them books its calls to the same file. The 30
is DEFAULT_BUDGET_USD, and LLM_BUDGET_USD changes it. Each call is booked under
a project name too, LLM_PROJECT or "deadpan", and this project stops at its own
ceiling, LLM_PROJECT_CEILING_USD or 4 USD, well inside the shared cap.

The ledger does not hardcode prices. Azure list prices change, and a stale rate
here would enforce the cap against a confident wrong number. Read the
per-million-token rates for your deployment off the Azure pricing page and set:

    LLM_PRICE_INPUT_PER_M=...
    LLM_PRICE_OUTPUT_PER_M=...

With those unset the ledger still counts tokens and calls, but it cannot
enforce a dollar cap, and `uv run spend` says so.

Copied from catch-rate's src/llm/budget.py; the project ceiling is new here.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_LEDGER = Path.home() / ".azure-llm-spend.json"
DEFAULT_BUDGET_USD = 30.0
DEFAULT_PROJECT_CEILING_USD = 4.0


class BudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class Spend:
    calls: int
    prompt_tokens: int
    completion_tokens: int
    usd: float | None

    def __str__(self) -> str:
        cost = f"${self.usd:.4f}" if self.usd is not None else "cost unknown"
        return (
            f"{self.calls} calls, {self.prompt_tokens} in / "
            f"{self.completion_tokens} out, {cost}"
        )


def _env_float(name: str) -> float | None:
    raw = os.getenv(name, "")
    if not raw.strip():
        return None
    try:
        return float(raw)
    except ValueError:
        # Reading a typo such as "0,25" as unset would switch the dollar cap off
        # without a word, so it fails loudly instead.
        raise ValueError(f"{name} is set to {raw!r}, which is not a number") from None


def _zero() -> dict[str, int]:
    return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}


class SpendLedger:
    """Read-modify-write on a shared JSON file.

    Not safe against two projects billing at the same instant, which at this
    scale means a lost record rather than a lost budget.
    """

    def __init__(
        self,
        path: Path | None = None,
        budget_usd: float | None = None,
        price_input_per_m: float | None = None,
        price_output_per_m: float | None = None,
        project: str | None = None,
        project_ceiling_usd: float | None = None,
    ):
        self.path = path or Path(os.getenv("LLM_SPEND_LEDGER", str(DEFAULT_LEDGER)))
        if budget_usd is None:
            budget_usd = _env_float("LLM_BUDGET_USD")
        # Not `or`: a budget of 0 means no spend at all, not the default.
        self.budget_usd = DEFAULT_BUDGET_USD if budget_usd is None else budget_usd
        if project_ceiling_usd is None:
            project_ceiling_usd = _env_float("LLM_PROJECT_CEILING_USD")
        self.project_ceiling_usd = (
            DEFAULT_PROJECT_CEILING_USD
            if project_ceiling_usd is None
            else project_ceiling_usd
        )
        self.price_in = (
            price_input_per_m
            if price_input_per_m is not None
            else _env_float("LLM_PRICE_INPUT_PER_M")
        )
        self.price_out = (
            price_output_per_m
            if price_output_per_m is not None
            else _env_float("LLM_PRICE_OUTPUT_PER_M")
        )
        self.project = project or os.getenv("LLM_PROJECT") or "deadpan"

    @property
    def priced(self) -> bool:
        return self.price_in is not None and self.price_out is not None

    def _read(self) -> dict:
        if not self.path.is_file():
            return {"total": _zero(), "projects": {}}
        text = self.path.read_text(encoding="utf-8")
        try:
            book = json.loads(text)
        except json.JSONDecodeError:
            book = None
        if not isinstance(book, dict) or not {"total", "projects"} <= book.keys():
            # Never reset here: read as empty, a truncated ledger would hand every
            # project its whole cap back.
            raise ValueError(
                f"the spend ledger at {self.path} is not one this module wrote "
                f"({len(text.encode('utf-8')):,} bytes). It holds every project's spend "
                "under the cap, so restore it from a backup or rebuild it by hand."
            )
        return book

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float | None:
        if not self.priced:
            return None
        return (
            prompt_tokens * self.price_in + completion_tokens * self.price_out
        ) / 1e6

    def _spend(self, scope: dict[str, int]) -> Spend:
        return Spend(
            calls=scope["calls"],
            prompt_tokens=scope["prompt_tokens"],
            completion_tokens=scope["completion_tokens"],
            usd=self.cost(scope["prompt_tokens"], scope["completion_tokens"]),
        )

    def total(self) -> Spend:
        return self._spend(self._read()["total"])

    def project_total(self, name: str | None = None) -> Spend:
        """What one project has booked, this ledger's own project unless named."""
        return self._spend(self._read()["projects"].get(name or self.project, _zero()))

    def check(self) -> None:
        """Called before a request, so a cap stops the next call.

        Checking after would only report the call that went over.
        """
        if not self.priced:
            return
        spent = self.total()
        if spent.usd >= self.budget_usd:
            raise BudgetExceeded(
                f"Azure spend has reached ${spent.usd:.2f} of the ${self.budget_usd:.2f} "
                f"cap ({spent}). Ledger: {self.path}. Raise LLM_BUDGET_USD deliberately "
                "or stop."
            )
        mine = self.project_total()
        if mine.usd >= self.project_ceiling_usd:
            raise BudgetExceeded(
                f"{self.project} has spent ${mine.usd:.2f} of its "
                f"${self.project_ceiling_usd:.2f} ceiling ({mine}). Ledger: {self.path}. "
                "Raise LLM_PROJECT_CEILING_USD deliberately or stop."
            )

    def record(self, prompt_tokens: int, completion_tokens: int) -> Spend:
        book = self._read()
        for scope in (
            book["total"],
            book["projects"].setdefault(self.project, _zero()),
        ):
            scope["calls"] += 1
            scope["prompt_tokens"] += prompt_tokens
            scope["completion_tokens"] += completion_tokens

        # Written beside the ledger and renamed over it: a Ctrl-C during a plain
        # write could truncate the one file every project's cap depends on.
        target = self.path.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, part = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".part", dir=target.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as sink:
                sink.write(json.dumps(book, indent=2) + "\n")
            os.replace(part, target)
        finally:
            Path(part).unlink(missing_ok=True)
        return self.total()
