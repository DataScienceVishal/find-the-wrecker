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
from dataclasses import dataclass
from pathlib import Path

from deadpan.llm.env import env_number
from deadpan.llm.jsonfile import write_json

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


COUNTS = ("calls", "prompt_tokens", "completion_tokens")


def _zero() -> dict[str, int]:
    return dict.fromkeys(COUNTS, 0)


def _is_scope(scope: object) -> bool:
    # type() rather than isinstance(), which would let True and False count.
    return isinstance(scope, dict) and all(
        type(scope.get(count)) is int and scope[count] >= 0 for count in COUNTS
    )


def _is_book(book: object) -> bool:
    return (
        isinstance(book, dict)
        and _is_scope(book.get("total"))
        and isinstance(book.get("projects"), dict)
        and all(_is_scope(scope) for scope in book["projects"].values())
    )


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
        missing_ok: bool = True,
    ):
        self.path = path or Path(os.getenv("LLM_SPEND_LEDGER", str(DEFAULT_LEDGER)))
        # True for the ledger in a laptop's home folder, which the first call
        # creates. The live server sets False: a share that has lost its ledger,
        # if only for a moment, must not read as one that has spent nothing.
        self.missing_ok = missing_ok
        if budget_usd is None:
            budget_usd = env_number("LLM_BUDGET_USD")
        # Not `or`: a budget of 0 means no spend at all, not the default.
        self.budget_usd = DEFAULT_BUDGET_USD if budget_usd is None else budget_usd
        if project_ceiling_usd is None:
            project_ceiling_usd = env_number("LLM_PROJECT_CEILING_USD")
        self.project_ceiling_usd = (
            DEFAULT_PROJECT_CEILING_USD
            if project_ceiling_usd is None
            else project_ceiling_usd
        )
        self.price_in = (
            price_input_per_m
            if price_input_per_m is not None
            else env_number("LLM_PRICE_INPUT_PER_M")
        )
        self.price_out = (
            price_output_per_m
            if price_output_per_m is not None
            else env_number("LLM_PRICE_OUTPUT_PER_M")
        )
        self.project = project or os.getenv("LLM_PROJECT") or "deadpan"

    @property
    def priced(self) -> bool:
        return self.price_in is not None and self.price_out is not None

    def _read(self) -> dict:
        if not self.path.exists():
            if self.missing_ok:
                return {"total": _zero(), "projects": {}}
            raise FileNotFoundError(f"there is no spend ledger at {self.path}")
        text = self.path.read_text(encoding="utf-8")
        try:
            book = json.loads(text)
        except json.JSONDecodeError:
            book = None
        if not _is_book(book):
            # Never reset here: read as empty, a truncated ledger would hand every
            # project its whole cap back. Every count is checked: one missing
            # from a single project would raise KeyError, which gets past every
            # caller that fails closed on this ValueError.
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

    def create(self) -> None:
        """Writes an empty ledger, for a share that has never held one.

        Refused where a ledger is already there, and where a .part beside it
        may hold the last write of one that a failed rename took away.
        """
        if self.path.exists():
            raise FileExistsError(
                f"There is already a spend ledger at {self.path}; it was left as it is."
            )
        parts = sorted(self.path.parent.glob(f".{self.path.name}.*.part"))
        if parts:
            raise FileExistsError(
                f"No ledger was written: {parts[-1]} may hold the last write of a "
                f"ledger that was here. If it does, rename it to {self.path.name}."
            )
        write_json(self.path, {"total": _zero(), "projects": {}}, indent=2)

    def record(self, prompt_tokens: int, completion_tokens: int) -> Spend:
        book = self._read()
        for scope in (
            book["total"],
            book["projects"].setdefault(self.project, _zero()),
        ):
            scope["calls"] += 1
            scope["prompt_tokens"] += prompt_tokens
            scope["completion_tokens"] += completion_tokens
        # Not a plain write: a Ctrl-C part way through one could truncate the
        # one file every project's cap depends on.
        write_json(self.path, book, indent=2)
        return self.total()
