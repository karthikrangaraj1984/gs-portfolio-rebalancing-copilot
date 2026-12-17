"""Paths and settings. Paths can be overridden with environment variables."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = Path(os.environ.get("REBAL_SEED", PROJECT_ROOT / "data" / "seed"))
DATA_DIR = Path(os.environ.get("REBAL_DATA", PROJECT_ROOT / "data"))
DB_PATH = Path(os.environ.get("REBAL_DB", DATA_DIR / "proposals.sqlite"))

# The bundled book is priced at the close on Tue 15 Dec 2026 and reviewed on Wed 16 Dec 2026. Trades in a
# proposal are assumed to settle with a trade date of the review date.
PRICE_DATE = date(2026, 12, 15)
AS_OF = date(2026, 12, 16)
TAX_YEAR_END = date(2026, 12, 31)

ASSET_CLASSES = ["us_large", "us_small", "intl_dev", "emerging", "bonds", "cash"]
CLASS_LABEL = {"us_large": "US large cap", "us_small": "US small cap", "intl_dev": "International developed",
               "emerging": "Emerging markets", "bonds": "Bonds", "cash": "Cash"}

# Tolerance bands, the "5/25 rule": a class may drift by 5 percentage points or 25% of its target, whichever is
# smaller, with a floor of 1 point. Outside the band the household is rebalanced back to target.
BAND_ABS_PP = 5.0
BAND_REL = 0.25
BAND_FLOOR_PP = 1.0

MIN_TRADE_USD = 1_000            # no trade smaller than this
WASH_WINDOW_DAYS = 30            # IRS wash-sale window: 30 days before and after a sale at a loss
HARVEST_MIN_LOSS_USD = 2_500     # a lot is worth harvesting if the loss is at least this...
HARVEST_MIN_LOSS_PCT = 5.0       # ...and at least this percentage of its cost
DEFER_WINDOW_DAYS = 30           # don't sell a short-term gain lot that turns long-term within this many days
NIIT_RATE = 3.8                  # net investment income tax, for households over the income threshold

# Approval policy
SECOND_APPROVAL_TAX_USD = 25_000          # estimated tax above this needs a supervising principal too
CONCENTRATION_PCT = 10.0                  # selling a position this large (share of household) needs one too
PRINCIPALS = {"Elena Ruiz"}               # supervising principals (synthetic)
