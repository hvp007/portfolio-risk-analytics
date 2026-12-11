# Portfolio Risk & Performance Analytics

An end-to-end analyst workflow in Python: collect market data, store it in SQLite, clean and validate it, analyse return and risk, and present the results in an interactive Streamlit dashboard (with dashboard-ready CSVs for BI tools).

**Business question:** How has an equal-weight portfolio of five assets (AAPL, MSFT, GLD, SPY, TLT) performed, how risky is it, and how reliable are the risk estimates?

## Workflow

![Pipeline diagram: collect, clean, store in SQLite, analyse, report](docs/workflow.svg)

| Stage | What it does |
|---|---|
| Collect | Daily prices via `yfinance`; 3-month Treasury yield scraped from treasury.gov as the risk-free rate (logged fallback if the scrape fails) |
| Store | SQLite database with `dim_asset`, `fact_price`, `fact_return`, a run log and a monthly-returns SQL view |
| Clean | Duplicate, gap, non-positive price and outlier checks; every fix is written to a data-quality log |
| Analyse | Return, volatility, Sharpe, drawdown, correlation, CAPM beta (OLS), VaR/CVaR, backtest, stress tests |
| Report | Interactive Streamlit dashboard, five charts, a plain-English `report.md`, and CSV exports for BI tools |

## Methods

- **CAPM:** OLS regression of daily excess returns on SPY excess returns, giving beta, alpha and R².
- **VaR / CVaR (99%):** historical and parametric (normal) estimates for the equal-weight portfolio.
- **Backtest:** *out-of-sample* rolling VaR, where each day's VaR uses only the previous 250 days, tested with the Kupiec proportion-of-failures likelihood-ratio test. Testing VaR on the same data that set it would make the breach rate match the target by construction, so the test could never fail.
- **Stress tests:** a −10% market shock (beta-weighted) and a correlation shock (all pairwise correlations set to 0.9, asset volatilities unchanged).

## Files

| File | Purpose |
|---|---|
| `app.py` | Interactive Streamlit dashboard (Overview, Risk, Model check, Assets, Data & method) |
| `make_dashboard_image.py` | Renders the one-page dashboard image (`docs/dashboard.png`) from the database |
| `Portfolio_Risk_Analytics.ipynb` | Step-by-step notebook with commentary |
| `portfolio_analytics_pipeline.py` | The same pipeline as a single command-line script |
| `requirements.txt` | Python dependencies |
| `outputs/` | Created on run: `portfolio.db`, `report.md`, `charts/`, `powerbi/` (BI-ready CSVs) |

## Quick start

```bash
pip install -r requirements.txt

# Interactive dashboard
streamlit run app.py

# Notebook
jupyter notebook Portfolio_Risk_Analytics.ipynb

# Or the command-line script
python portfolio_analytics_pipeline.py --start 2018-01-01
```

`--offline` (script), `OFFLINE = True` (notebook) or the **Demo mode** switch (dashboard) use **simulated** prices so the pipeline can be tested without internet. Never report demo results as market findings.

## Dashboard

The Streamlit app has sidebar controls (start date, assets, VaR confidence, backtest window) and five tabs:

| Tab | Contents |
|---|---|
| Overview | KPI cards, growth of 100, monthly-return heatmap |
| Risk | Drawdown, correlation, return distribution with VaR, stress scenarios |
| Model check | Out-of-sample VaR backtest with the Kupiec verdict |
| Assets | CAPM beta, Sharpe, risk vs return, metrics table (CSV download) |
| Data & method | Data-quality log and method notes |

One-page summary (generated from the database with `make_dashboard_image.py`):

![One-page dashboard summary: KPIs, growth, drawdown, correlation, beta and VaR backtest](docs/dashboard.png)

Screenshots of the interactive app:

![Overview tab: KPI cards and growth of 100 invested](docs/screenshots/1_overview.png)

| Risk | Model check |
|---|---|
| ![Risk tab: drawdown and correlation](docs/screenshots/2_risk_drawdown_correlation.png) | ![Model check tab: out-of-sample VaR backtest](docs/screenshots/4_model_check.png) |

| Risk (stress and VaR) | Assets |
|---|---|
| ![Risk tab: return distribution, VaR and stress scenarios](docs/screenshots/3_risk_stress_var.png) | ![Assets tab: CAPM beta and Sharpe ratio](docs/screenshots/5_assets_beta_sharpe.png) |

![Assets tab: risk vs return and metrics table](docs/screenshots/6_assets_table.png)

## Findings

Snapshot from live data, 3 Jan 2018 to 11 Dec 2026, equal-weight portfolio, risk-free rate 4.24% (13-week T-bill). Figures change as data refreshes.

- **Portfolio:** 17.0% annual return, 15.0% volatility, Sharpe 0.85, maximum drawdown -24.6%.
- **Best and worst assets:** AAPL had the highest Sharpe ratio (0.95). TLT (long-term Treasuries) lost 0.7% a year with a -48.4% maximum drawdown.
- **Market sensitivity:** AAPL and MSFT have betas of about 1.2. GLD (0.13) and TLT (-0.11) barely move with the market, so they diversify the equity holdings.
- **Daily tail risk (99%):** on 1 day in 100 the portfolio is expected to lose at least 2.39% (historical) or 2.14% (normal model). The average loss on those days is 3.39%. The normal model understates the risk because returns have fat tails.
- **Stress tests:** a 10% market fall would cost about 6.7% of the portfolio. If all correlations rose to 0.9, volatility would climb from about 15% to 21.4%.
- **Backtest:** the out-of-sample 99% VaR was breached 31 times in 1,998 days, against about 20 expected (Kupiec p = 0.022, model rejected). Breaches cluster in early 2020 and again in 2022, when volatility jumped faster than a 250-day window could adapt. Kupiec counts breaches but ignores clustering, so a conditional-coverage test (Christoffersen) would be a natural next step.

## Using other BI tools

The pipeline also exports tidy CSVs to `outputs/powerbi/` that load into Power BI, Tableau or Looker Studio (or connect to `portfolio.db` through an ODBC SQLite driver):

- `dim_asset.csv` – asset class and role
- `fact_price.csv`, `fact_return.csv`, `vw_monthly_returns.csv` – daily and monthly data
- `asset_metrics.csv` – return, volatility, Sharpe, drawdown, beta, alpha
- `portfolio_daily.csv` – portfolio return, cumulative growth, drawdown
- `var_backtest_daily.csv` – daily return, rolling VaR and breach flag

## Limitations

- Five assets, equal weights, daily rebalancing, no transaction costs or taxes.
- Results are descriptive and based on past data; they are not predictions or investment advice.
- Historical VaR assumes the past is representative; normal-model VaR understates tail risk when returns are fat-tailed.
- The Treasury scrape depends on the page layout and may need updating if the site changes.

## Acknowledgement

The risk-metric ideas are adapted from public course material on market risk analysis (CAPM, VaR, Kupiec backtest, stress testing). This version is a rewrite with SQL storage, data validation, an out-of-sample backtest, and reporting.
