"""`uv run spend`: what this project and every project together have booked."""

from deadpan.llm.budget import SpendLedger


def main() -> None:
    ledger = SpendLedger()
    print(f"Ledger: {ledger.path}")
    print(
        f"{ledger.project}: {ledger.project_total()} of ${ledger.project_ceiling_usd:.2f}"
    )
    print(f"All projects: {ledger.total()} of ${ledger.budget_usd:.2f}")
    if not ledger.priced:
        print(
            "LLM_PRICE_INPUT_PER_M and LLM_PRICE_OUTPUT_PER_M are not set, so neither "
            "dollar cap is enforced. Set them from the Azure pricing page."
        )
