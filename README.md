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

## Dashboard design

Planned dashboard layout. **This is a design mockup built with simulated, illustrative data, not a screenshot of results.** Real screenshots will replace it once the report is built on live data.

![Dashboard design mockup: KPI cards, growth, drawdown, correlation, beta and VaR backtest](docs/dashboard_mockup.png)

What each visual is for:

| Visual | Question it answers |
|---|---|
| KPI cards | What is the headline return, risk and worst loss? |
| Growth of 100 | How did each asset grow over the period? |
| Drawdown | How deep and how long were the losses? |
| Correlation heatmap | Which assets diversify each other? |
| CAPM beta | Which assets amplify or dampen market moves? |
| VaR backtest | Do the risk estimates hold up out of sample? |

## Methods

- **CAPM:** OLS regression of daily excess returns on SPY excess returns, giving beta, alpha and R².
- **VaR / CVaR (99%):** historical and parametric (normal) estimates for the equal-weight portfolio.
- **Backtest:** *out-of-sample* rolling VaR, where each day's VaR uses only the previous 250 days, tested with the Kupiec proportion-of-failures likelihood-ratio test. Testing VaR on the same data that set it would make the breach rate match the target by construction, so the test could never fail.
- **Stress tests:** a −10% market shock (beta-weighted) and a correlation shock (all pairwise correlations set to 0.9, asset volatilities unchanged).

## Files

| File | Purpose |
|---|---|
| `app.py` | Interactive Streamlit dashboard (Overview, Risk, Model check, Assets, Data & method) |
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
