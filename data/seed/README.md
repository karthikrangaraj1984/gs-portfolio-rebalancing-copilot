# Synthetic book

Built by `python -m rebal.generate` (deterministic). Everything here is invented.

| File | Contents |
|---|---|
| securities.csv | 12 index funds and 2 single stocks: asset class, index tracked, price (15 Dec 2026 close), role (primary, alternate, tax_exempt) and the replacement fund on a different index |
| models.csv | Target weights for the Conservative, Balanced, Growth and Aggressive models |
| households.csv | 8 households: advisor, model, account authority, tax rates, gains realized this year, gains budget, concentrated and restricted securities |
| accounts.csv | 13 accounts (taxable, IRA, Roth) with cash |
| lots.csv | 75 tax lots: shares, cost per share, acquisition date |
| transactions.csv | The last 60 days: purchases, dividend reinvestments, a loss sale, a deposit, a withdrawal |
| scheduled.csv | A monthly Roth auto-invest and an RMD withdrawal |
