# Portfolio Risk & Performance Analytics

An end-to-end analyst workflow in Python: collect market data, store it in SQLite, clean and validate it, analyse return and risk, and publish results for Power BI.

**Business question:** How has an equal-weight portfolio of five assets (AAPL, MSFT, GLD, SPY, TLT) performed, how risky is it, and how reliable are the risk estimates?

## Workflow

```
Yahoo Finance API ─┐
                   ├─► clean & validate ─► SQLite ─► analysis ─► charts + report + Power BI CSVs
US Treasury (scrape)┘
```

| Stage | What it does |
|---|---|
| Collect | Daily prices via `yfinance`; 3-month Treasury yield scraped from treasury.gov as the risk-free rate (logged fallback if the scrape fails) |
| Store | SQLite database with `dim_asset`, `fact_price`, `fact_return`, a run log and a monthly-returns SQL view |
| Clean | Duplicate, gap, non-positive price and outlier checks; every fix is written to a data-quality log |
| Analyse | Return, volatility, Sharpe, drawdown, correlation, CAPM beta (OLS), VaR/CVaR, backtest, stress tests |
| Report | Five charts, a plain-English `report.md`, and CSVs for Power BI |

## Methods

- **CAPM:** OLS regression of daily excess returns on SPY excess returns, giving beta, alpha and R².
- **VaR / CVaR (99%):** historical and parametric (normal) estimates for the equal-weight portfolio.
- **Backtest:** *out-of-sample* rolling VaR, where each day's VaR uses only the previous 250 days, tested with the Kupiec proportion-of-failures likelihood-ratio test. Testing VaR on the same data that set it would make the breach rate match the target by construction, so the test could never fail.
- **Stress tests:** a −10% market shock (beta-weighted) and a correlation shock (all pairwise correlations set to 0.9, asset volatilities unchanged).

## Files

| File | Purpose |
|---|---|
| `Portfolio_Risk_Analytics.ipynb` | Step-by-step notebook with commentary |
| `portfolio_analytics_pipeline.py` | The same pipeline as a single command-line script |
| `outputs/` | Created on run: `portfolio.db`, `report.md`, `charts/`, `powerbi/` |

## Quick start

```bash
pip install pandas numpy scipy statsmodels matplotlib seaborn yfinance requests beautifulsoup4 lxml tabulate jupyter

# Notebook
jupyter notebook Portfolio_Risk_Analytics.ipynb

# Or the script
python portfolio_analytics_pipeline.py --start 2018-01-01
```

`--offline` (script) or `OFFLINE = True` (notebook) uses **simulated** prices so the pipeline can be tested without internet. Never report offline results as market findings.

## Power BI

Import the CSVs in `outputs/powerbi/` (or connect to `portfolio.db` through an ODBC SQLite driver):

- `dim_asset.csv` – asset class and role
- `fact_price.csv`, `fact_return.csv`, `vw_monthly_returns.csv` – daily and monthly data
- `asset_metrics.csv` – return, volatility, Sharpe, drawdown, beta, alpha
- `portfolio_daily.csv` – portfolio return, cumulative growth, drawdown
- `var_backtest_daily.csv` – daily return, rolling VaR and breach flag

Suggested report pages: **Overview** (growth, KPIs), **Risk** (drawdown, VaR, correlation), **Model check** (backtest breaches), **Assets** (beta and Sharpe comparison).

## Limitations

- Five assets, equal weights, daily rebalancing, no transaction costs or taxes.
- Results are descriptive and based on past data; they are not predictions or investment advice.
- Historical VaR assumes the past is representative; normal-model VaR understates tail risk when returns are fat-tailed.
- The Treasury scrape depends on the page layout and may need updating if the site changes.

## Acknowledgement

The risk-metric ideas are adapted from public course material on market risk analysis (CAPM, VaR, Kupiec backtest, stress testing). This version is a rewrite with SQL storage, data validation, an out-of-sample backtest, and reporting.
