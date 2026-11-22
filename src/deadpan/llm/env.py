"""Numbers read from environment variables, checked before anything uses them.

One helper for the adapter's settings, the spend ledger and the server's daily
limits, so that all of them refuse the same bad values.
"""

import math
import os


def env_number(
    name: str, kind: type = float, default: float | None = None
) -> float | None:
    """Reads a numeric setting: `default` when the variable is unset or blank,
    otherwise its value as `kind`.

    Each setting read this way is a price, a cap, a wait, a count or the
    temperature, and none of them makes sense below zero. A value that does not
    parse, is not finite or is negative raises ValueError naming the variable,
    rather than being read as the default or taken as given. Read as unset, a
    typo such as "0,25" would switch the dollar cap off without a word. float()
    accepts "nan", "inf" and "1e999", and a nan price, an infinite cap or a
    negative price can each leave the cap unable to stop a call.
    """
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        number = kind(raw)
    except ValueError:
        raise ValueError(f"{name} is set to {raw!r}, which is not a number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} is set to {raw!r}, which is not a finite number")
    if number < 0:
        raise ValueError(f"{name} is set to {raw!r}, which is negative")
    return number
