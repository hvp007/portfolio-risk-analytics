#!/usr/bin/env python3
"""
Portfolio Risk & Performance Analytics Pipeline
================================================
An end-to-end analyst workflow on a 5-asset portfolio (AAPL, MSFT, GLD, SPY, TLT):

    collect  ->  store  ->  clean  ->  analyse  ->  report  ->  Power BI

1. COLLECT  Daily prices from a finance API (yfinance) and the current risk-free
            rate scraped from the US Treasury website (falls back to a default).
2. STORE    Everything is loaded into a SQLite database (single source of truth)
            with SQL views that Power BI can read directly.
3. CLEAN    Validation checks (gaps, duplicates, outliers) are logged, not hidden.
4. ANALYSE  Returns, volatility, correlation, drawdown, Sharpe, CAPM beta (OLS),
            VaR / CVaR, rolling out-of-sample VaR backtest (Kupiec test),
            and simple stress scenarios.
5. REPORT   Charts (PNG), a plain-English Markdown report, and CSV exports for
            Power BI dashboards.

Usage
-----
    python portfolio_analytics_pipeline.py                 # live data
    python portfolio_analytics_pipeline.py --start 2018-01-01
    python portfolio_analytics_pipeline.py --offline       # SYNTHETIC data, for
                                                           # testing the pipeline only

Requirements
------------
    pip install pandas numpy scipy statsmodels matplotlib seaborn yfinance requests beautifulsoup4 lxml tabulate

Notes
-----
* --offline generates simulated prices. Results from it are meaningless as
  market findings; it exists only so the pipeline can be tested without internet.
* This is a learning/portfolio project, not investment advice.
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import seaborn as sns  # noqa: E402
import statsmodels.api as sm  # noqa: E402
from scipy.stats import chi2, norm, skew, kurtosis  # noqa: E402

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
TICKERS = ["AAPL", "MSFT", "GLD", "SPY", "TLT"]
MARKET = "SPY"                      # benchmark used for CAPM beta
TRADING_DAYS = 252
VAR_ALPHA = 0.01                    # 99% VaR
BACKTEST_WINDOW = 250               # rolling window for out-of-sample VaR
DEFAULT_RISK_FREE = 0.045           # used only if the scrape fails
TREASURY_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/"
    "interest-rates/TextView?type=daily_treasury_yield_curve&field_tdr_date_value_month={ym}"
)

OUT = Path("outputs")
DB_PATH = OUT / "portfolio.db"
CHART_DIR = OUT / "charts"
BI_DIR = OUT / "powerbi"

log = logging.getLogger("pipeline")


# --------------------------------------------------------------------------- #
# 1. COLLECT
# --------------------------------------------------------------------------- #
def fetch_prices_api(start: str) -> pd.DataFrame:
    """Download adjusted close prices from Yahoo Finance via yfinance."""
    import yfinance as yf

    raw = yf.download(TICKERS, start=start, auto_adjust=True, progress=False)
    if raw.empty:
        raise RuntimeError("yfinance returned no data (network blocked or bad tickers).")
    prices = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
    prices.index = pd.to_datetime(prices.index).tz_localize(None)
    return prices[TICKERS]


def simulate_prices(start: str, seed: int = 42) -> pd.DataFrame:
    """SYNTHETIC correlated prices (geometric Brownian motion) for offline testing."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, datetime.today())
    mu = np.array([0.12, 0.13, 0.05, 0.10, 0.02]) / TRADING_DAYS
    vol = np.array([0.30, 0.28, 0.15, 0.17, 0.14]) / np.sqrt(TRADING_DAYS)
    corr = np.array([
        [1.0, 0.7, 0.1, 0.8, -0.2],
        [0.7, 1.0, 0.1, 0.8, -0.2],
        [0.1, 0.1, 1.0, 0.1, 0.2],
        [0.8, 0.8, 0.1, 1.0, -0.3],
        [-0.2, -0.2, 0.2, -0.3, 1.0],
    ])
    cov = np.outer(vol, vol) * corr
    # Student-t shocks so the data has realistic fat tails
    z = rng.multivariate_normal(np.zeros(5), cov, size=len(idx))
    z *= np.sqrt(4 / rng.chisquare(4, size=(len(idx), 1)))
    rets = mu + z
    return pd.DataFrame(100 * np.exp(np.cumsum(rets, axis=0)), index=idx, columns=TICKERS)


def _treasury_scrape() -> tuple[float, str]:
    """Scrape the latest 3-month Treasury yield from treasury.gov (HTML table)."""
    import requests
    from bs4 import BeautifulSoup

    ym = datetime.today().strftime("%Y%m")
    html = requests.get(TREASURY_URL.format(ym=ym), timeout=15,
                        headers={"User-Agent": "Mozilla/5.0 (analytics-portfolio-project)"})
    html.raise_for_status()
    table = BeautifulSoup(html.text, "lxml").find("table")
    header = [th.get_text(strip=True) for th in table.find_all("th")]
    last_row = [td.get_text(strip=True) for td in table.find_all("tr")[-1].find_all("td")]
    col = header.index("3 Mo")
    return float(last_row[col]) / 100, f"US Treasury 3-month yield ({last_row[0]}), scraped"


def _irx_from_api() -> tuple[float, str]:
    """Fallback: 13-week T-bill yield (^IRX) from the same finance API used for prices."""
    import yfinance as yf

    px = yf.download("^IRX", period="10d", progress=False, auto_adjust=True)["Close"].dropna()
    if isinstance(px, pd.DataFrame):
        px = px.iloc[:, 0]
    return float(px.iloc[-1]) / 100, f"13-week T-bill yield (^IRX, {px.index[-1]:%Y-%m-%d}) via finance API"


def scrape_risk_free_rate() -> tuple[float, str]:
    """
    Risk-free rate, in order of preference:
    1) scrape the US Treasury website, 2) 13-week T-bill yield from the finance API,
    3) a default assumption. Returns (annual_rate_as_decimal, source_description).
    """
    for fetch in (_treasury_scrape, _irx_from_api):
        try:
            rate, src = fetch()
            if 0 <= rate < 0.2:                      # sanity check: 0-20%
                return rate, src
            log.warning("Ignoring implausible risk-free rate %.4f from %s", rate, fetch.__name__)
        except Exception as exc:  # noqa: BLE001 - any failure -> try next source, but log it
            log.warning("%s failed (%s).", fetch.__name__, exc)
    log.warning("Using default risk-free rate %.2f%%.", DEFAULT_RISK_FREE * 100)
    return DEFAULT_RISK_FREE, "default assumption (live sources failed)"


# --------------------------------------------------------------------------- #
# 2. STORE (SQLite)
# --------------------------------------------------------------------------- #
SCHEMA = """
CREATE TABLE IF NOT EXISTS dim_asset (
    ticker TEXT PRIMARY KEY, asset_class TEXT, role TEXT
);
CREATE TABLE IF NOT EXISTS fact_price (
    date TEXT NOT NULL, ticker TEXT NOT NULL, close REAL NOT NULL, source TEXT NOT NULL,
    PRIMARY KEY (date, ticker)
);
CREATE TABLE IF NOT EXISTS fact_return (
    date TEXT NOT NULL, ticker TEXT NOT NULL, simple_return REAL, log_return REAL,
    PRIMARY KEY (date, ticker)
);
CREATE TABLE IF NOT EXISTS run_log (
    run_at TEXT, data_source TEXT, rows_loaded INTEGER, risk_free REAL, risk_free_source TEXT,
    dq_notes TEXT
);
DROP VIEW IF EXISTS vw_monthly_returns;
CREATE VIEW vw_monthly_returns AS
    SELECT substr(date, 1, 7) AS month, ticker,
           ROUND(100 * (EXP(SUM(log_return)) - 1), 3) AS monthly_return_pct
    FROM fact_return GROUP BY month, ticker;
"""

ASSET_META = {
    "AAPL": ("Equity", "US large-cap tech"),
    "MSFT": ("Equity", "US large-cap tech"),
    "GLD": ("Commodity", "Gold - diversifier"),
    "SPY": ("Equity", "US market benchmark"),
    "TLT": ("Bond", "Long-term US Treasuries"),
}


def load_to_sqlite(prices: pd.DataFrame, source: str, rf: float, rf_src: str, dq_notes: str) -> sqlite3.Connection:
    OUT.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    # Replace, not append: avoids mixing rows from an earlier run (e.g. demo vs live data)
    con.execute("DELETE FROM fact_price")
    con.execute("DELETE FROM fact_return")

    con.executemany("INSERT OR REPLACE INTO dim_asset VALUES (?,?,?)",
                    [(t, *ASSET_META[t]) for t in TICKERS])

    long_px = (prices.stack().rename("close").reset_index()
               .rename(columns={"level_0": "date", "level_1": "ticker", prices.index.name or "index": "date"}))
    long_px.columns = ["date", "ticker", "close"]
    long_px["date"] = long_px["date"].dt.strftime("%Y-%m-%d")
    long_px["source"] = source
    con.executemany("INSERT OR REPLACE INTO fact_price VALUES (?,?,?,?)", long_px.values.tolist())

    simple = prices.pct_change().dropna()
    logr = np.log(prices).diff().dropna()
    ret = pd.concat({"simple_return": simple.stack(), "log_return": logr.stack()}, axis=1).reset_index()
    ret.columns = ["date", "ticker", "simple_return", "log_return"]
    ret["date"] = ret["date"].dt.strftime("%Y-%m-%d")
    con.executemany("INSERT OR REPLACE INTO fact_return VALUES (?,?,?,?)", ret.values.tolist())

    con.execute("INSERT INTO run_log VALUES (?,?,?,?,?,?)",
                (datetime.now().isoformat(timespec="seconds"), source, len(long_px), rf, rf_src, dq_notes))
    con.commit()
    return con


# --------------------------------------------------------------------------- #
# 3. CLEAN / VALIDATE
# --------------------------------------------------------------------------- #
def clean_and_validate(prices: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Basic data-quality checks. Every fix is recorded so nothing is silently changed."""
    notes: list[str] = []
    n0 = len(prices)

    dups = prices.index.duplicated().sum()
    if dups:
        prices = prices[~prices.index.duplicated(keep="last")]
        notes.append(f"{dups} duplicate dates removed")

    prices = prices.sort_index()
    missing = int(prices.isna().sum().sum())
    if missing:
        prices = prices.ffill(limit=3)          # fill only short gaps (<=3 days)
        notes.append(f"{missing} missing values; short gaps forward-filled")
    before = len(prices)
    prices = prices.dropna()
    if before - len(prices):
        notes.append(f"{before - len(prices)} rows dropped (gaps too long to fill)")

    if (prices <= 0).any().any():
        raise ValueError("Non-positive prices found - data is corrupt.")

    jumps = (prices.pct_change().abs() > 0.25).sum().sum()
    if jumps:
        notes.append(f"{int(jumps)} daily moves >25% flagged (check for splits / bad ticks)")

    notes.append(f"{n0} rows in, {len(prices)} rows out")
    msg = "; ".join(notes)
    log.info("Data quality: %s", msg)
    return prices, msg


# --------------------------------------------------------------------------- #
# 4. ANALYSE
# --------------------------------------------------------------------------- #
def asset_summary(returns: pd.DataFrame, rf: float) -> pd.DataFrame:
    ann_ret = (1 + returns.mean()) ** TRADING_DAYS - 1
    ann_vol = returns.std() * np.sqrt(TRADING_DAYS)
    cum = (1 + returns).cumprod()
    mdd = ((cum - cum.cummax()) / cum.cummax()).min()
    return pd.DataFrame({
        "annual_return": ann_ret,
        "annual_volatility": ann_vol,
        "sharpe": (ann_ret - rf) / ann_vol,
        "max_drawdown": mdd,
        "skew": returns.apply(skew),
        "excess_kurtosis": returns.apply(kurtosis),
    })


def capm_table(returns: pd.DataFrame, rf: float) -> pd.DataFrame:
    """OLS of daily excess asset returns on daily excess market returns."""
    rf_d = rf / TRADING_DAYS
    mkt = returns[MARKET] - rf_d
    rows = []
    for t in returns.columns:
        y = returns[t] - rf_d
        res = sm.OLS(y, sm.add_constant(mkt)).fit()
        beta = res.params.iloc[1]
        mkt_ann = (1 + returns[MARKET].mean()) ** TRADING_DAYS - 1
        rows.append({
            "ticker": t, "beta": beta, "alpha_annual": res.params.iloc[0] * TRADING_DAYS,
            "r_squared": res.rsquared, "beta_p_value": res.pvalues.iloc[1],
            "capm_expected_return": rf + beta * (mkt_ann - rf),
        })
    return pd.DataFrame(rows).set_index("ticker")


def var_cvar(port: pd.Series, alpha: float = VAR_ALPHA) -> dict:
    var_hist = -np.quantile(port, alpha)
    var_param = -(port.mean() + norm.ppf(alpha) * port.std())
    cvar_hist = -port[port <= -var_hist].mean()
    return {"VaR_historical": var_hist, "VaR_parametric": var_param, "CVaR_historical": cvar_hist}


def kupiec_pof(breaches: int, n: int, alpha: float) -> tuple[float, float]:
    """Kupiec proportion-of-failures likelihood-ratio test. Returns (LR stat, p-value)."""
    if breaches in (0, n):
        pi = min(max(breaches / n, 1e-12), 1 - 1e-12)
    else:
        pi = breaches / n
    ll0 = (n - breaches) * np.log(1 - alpha) + breaches * np.log(alpha)
    ll1 = (n - breaches) * np.log(1 - pi) + breaches * np.log(pi)
    lr = -2 * (ll0 - ll1)
    return lr, 1 - chi2.cdf(lr, df=1)


def rolling_var_backtest(port: pd.Series, window: int = BACKTEST_WINDOW, alpha: float = VAR_ALPHA) -> dict:
    """
    OUT-OF-SAMPLE backtest: each day's VaR uses only the previous `window` days,
    then is compared with that day's actual return. (Using the same sample to set
    and test VaR would make the breach rate ~alpha by construction.)
    """
    var_series = -port.rolling(window).quantile(alpha).shift(1)
    test = pd.concat([port.rename("ret"), var_series.rename("var")], axis=1).dropna()
    breach = test["ret"] < -test["var"]
    lr, p = kupiec_pof(int(breach.sum()), len(test), alpha)
    return {
        "observations": len(test), "breaches": int(breach.sum()),
        "expected_breaches": round(len(test) * alpha, 1),
        "breach_rate": breach.mean(), "kupiec_LR": lr, "kupiec_p_value": p,
        "verdict": "Model acceptable (cannot reject)" if p > 0.05 else "Model rejected at 5% level",
        "series": test.assign(breach=breach),
    }


def stress_tests(returns: pd.DataFrame, betas: pd.Series, weights: np.ndarray) -> dict:
    # 1) Market shock: SPY -10% -> beta-weighted portfolio loss
    shock = -0.10
    loss = float((weights * betas.reindex(returns.columns).values * shock).sum())

    # 2) Correlation shock: keep each asset's own volatility, force pairwise corr to 0.9
    vols = returns.std().values
    corr_stress = np.full((len(vols), len(vols)), 0.9)
    np.fill_diagonal(corr_stress, 1.0)                      # diagonal stays 1
    cov_stress = np.outer(vols, vols) * corr_stress
    vol_stress = float(np.sqrt(weights @ cov_stress @ weights) * np.sqrt(TRADING_DAYS))
    vol_base = float(np.sqrt(weights @ returns.cov().values @ weights) * np.sqrt(TRADING_DAYS))
    return {"market_shock_-10pct_loss": loss, "base_portfolio_vol": vol_base,
            "high_correlation_vol": vol_stress}


# --------------------------------------------------------------------------- #
# 5. REPORT
# --------------------------------------------------------------------------- #
def make_charts(prices, returns, port, summary, capm, bt) -> None:
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    sns.set_theme(style="whitegrid")

    (prices / prices.iloc[0] * 100).plot(figsize=(11, 5), title="Growth of 100 invested")
    plt.ylabel("Value"); plt.tight_layout(); plt.savefig(CHART_DIR / "01_growth_of_100.png", dpi=140); plt.close()

    plt.figure(figsize=(7, 5.5))
    sns.heatmap(returns.corr(), annot=True, fmt=".2f", cmap="vlag", center=0)
    plt.title("Correlation of daily returns"); plt.tight_layout()
    plt.savefig(CHART_DIR / "02_correlation.png", dpi=140); plt.close()

    cum = (1 + port).cumprod()
    dd = (cum - cum.cummax()) / cum.cummax()
    fig, ax = plt.subplots(2, 1, figsize=(11, 6), sharex=True)
    cum.plot(ax=ax[0], title="Equal-weight portfolio: cumulative growth")
    dd.plot(ax=ax[1], color="firebrick", title="Drawdown"); ax[1].fill_between(dd.index, dd, 0, color="firebrick", alpha=.25)
    plt.tight_layout(); plt.savefig(CHART_DIR / "03_portfolio_drawdown.png", dpi=140); plt.close()

    capm["beta"].plot.bar(figsize=(7, 4), title=f"CAPM beta vs {MARKET}", color="steelblue")
    plt.axhline(1, color="grey", ls="--"); plt.tight_layout()
    plt.savefig(CHART_DIR / "04_betas.png", dpi=140); plt.close()

    s = bt["series"]
    plt.figure(figsize=(11, 4.5))
    plt.plot(s.index, s["ret"], lw=.6, label="Daily return")
    plt.plot(s.index, -s["var"], color="orange", lw=1, label="99% VaR (rolling)")
    plt.scatter(s.index[s["breach"]], s["ret"][s["breach"]], color="red", s=18, zorder=3, label="Breach")
    plt.legend(); plt.title("Out-of-sample VaR backtest"); plt.tight_layout()
    plt.savefig(CHART_DIR / "05_var_backtest.png", dpi=140); plt.close()


def export_for_power_bi(con, summary, capm, bt, port) -> None:
    BI_DIR.mkdir(parents=True, exist_ok=True)
    pd.read_sql("SELECT * FROM dim_asset", con).to_csv(BI_DIR / "dim_asset.csv", index=False)
    pd.read_sql("SELECT * FROM fact_price", con).to_csv(BI_DIR / "fact_price.csv", index=False)
    pd.read_sql("SELECT * FROM fact_return", con).to_csv(BI_DIR / "fact_return.csv", index=False)
    pd.read_sql("SELECT * FROM vw_monthly_returns", con).to_csv(BI_DIR / "vw_monthly_returns.csv", index=False)
    summary.join(capm).reset_index().rename(columns={"index": "ticker"}).to_csv(BI_DIR / "asset_metrics.csv", index=False)
    cum = (1 + port).cumprod()
    pd.DataFrame({"date": port.index.strftime("%Y-%m-%d"), "portfolio_return": port.values,
                  "cumulative": cum.values, "drawdown": ((cum - cum.cummax()) / cum.cummax()).values}
                 ).to_csv(BI_DIR / "portfolio_daily.csv", index=False)
    bt["series"].reset_index().rename(columns={"index": "date"}).to_csv(BI_DIR / "var_backtest_daily.csv", index=False)


def write_report(summary, capm, port_stats, vars_, bt, stress, rf, rf_src, source, dq, period) -> Path:
    best = summary["sharpe"].idxmax()
    worst_dd = summary["max_drawdown"].idxmin()
    hi_beta = capm["beta"].idxmax()
    lo_beta = capm["beta"].idxmin()
    synthetic = "SYNTHETIC (test run - not real market results)" if source == "synthetic" else source

    md = f"""# Portfolio Risk & Performance Report
Generated {datetime.now():%Y-%m-%d %H:%M} | Data: {synthetic} | Period: {period}

## Key findings
- **Best risk-adjusted asset:** {best} (Sharpe {summary.loc[best, 'sharpe']:.2f}).
- **Deepest drawdown:** {worst_dd} fell {summary.loc[worst_dd, 'max_drawdown']:.1%} from its peak.
- **Market sensitivity:** {hi_beta} is the most sensitive to the market (beta {capm.loc[hi_beta, 'beta']:.2f});
  {lo_beta} the least (beta {capm.loc[lo_beta, 'beta']:.2f}) - useful as a diversifier.
- **Equal-weight portfolio:** {port_stats['ret']:.1%} annual return, {port_stats['vol']:.1%} volatility,
  Sharpe {port_stats['sharpe']:.2f}, max drawdown {port_stats['mdd']:.1%}.
- **Worst-day risk (99%):** on 1 day in 100 the portfolio is expected to lose at least
  {vars_['VaR_historical']:.2%} (historical) / {vars_['VaR_parametric']:.2%} (normal model);
  the average loss on those days is about {vars_['CVaR_historical']:.2%}.
- **Backtest:** {bt['breaches']} breaches in {bt['observations']} days (expected about {bt['expected_breaches']}).
  Kupiec p-value {bt['kupiec_p_value']:.3f} -> **{bt['verdict']}**.
- **Stress:** a 10% market fall would cost roughly {abs(stress['market_shock_-10pct_loss']):.1%}.
  If correlations rose to 0.9, volatility would go from {stress['base_portfolio_vol']:.1%} to {stress['high_correlation_vol']:.1%}.

## Asset summary
{summary.round(3).to_markdown()}

## CAPM (OLS vs {MARKET}, risk-free {rf:.2%} - {rf_src})
{capm.round(3).to_markdown()}

## Data quality log
{dq}

## Method notes & limitations
- Returns are simple daily returns; the portfolio is equal-weighted and rebalanced daily.
- The backtest is out-of-sample: each day's VaR uses only the previous {BACKTEST_WINDOW} days.
- Historical VaR assumes the past is representative; the normal-model VaR understates tail risk
  when returns are fat-tailed (see excess kurtosis above).
- 5 assets and one benchmark is a small universe; results are descriptive, not predictive.
"""
    path = OUT / "report.md"
    path.write_text(md, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default="2015-01-01", help="start date YYYY-MM-DD")
    ap.add_argument("--offline", action="store_true", help="use SYNTHETIC data (pipeline testing only)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    # 1. collect
    if args.offline:
        log.warning("OFFLINE MODE: using simulated prices. Do not report these as real results.")
        prices, source = simulate_prices(args.start), "synthetic"
        rf, rf_src = DEFAULT_RISK_FREE, "default assumption (offline mode)"
    else:
        prices, source = fetch_prices_api(args.start), "yfinance"
        rf, rf_src = scrape_risk_free_rate()
    log.info("Risk-free rate: %.2f%% (%s)", rf * 100, rf_src)

    # 3. clean (before storing)
    prices, dq = clean_and_validate(prices)

    # 2. store
    con = load_to_sqlite(prices, source, rf, rf_src, dq)

    # 4. analyse - read back from SQL, as a downstream analyst would
    ret_long = pd.read_sql("SELECT date, ticker, simple_return FROM fact_return", con, parse_dates=["date"])
    returns = ret_long.pivot(index="date", columns="ticker", values="simple_return")[TICKERS]
    weights = np.repeat(1 / len(TICKERS), len(TICKERS))
    port = returns.dot(weights).rename("portfolio")

    summary = asset_summary(returns, rf)
    capm = capm_table(returns, rf)
    p_ann = (1 + port.mean()) ** TRADING_DAYS - 1
    p_vol = port.std() * np.sqrt(TRADING_DAYS)
    cum = (1 + port).cumprod()
    port_stats = {"ret": p_ann, "vol": p_vol, "sharpe": (p_ann - rf) / p_vol,
                  "mdd": ((cum - cum.cummax()) / cum.cummax()).min()}
    vars_ = var_cvar(port)
    bt = rolling_var_backtest(port)
    stress = stress_tests(returns, capm["beta"], weights)

    # 5. report
    make_charts(prices, returns, port, summary, capm, bt)
    export_for_power_bi(con, summary, capm, bt, port)
    period = f"{returns.index[0]:%Y-%m-%d} to {returns.index[-1]:%Y-%m-%d}"
    report = write_report(summary, capm, port_stats, vars_, bt, stress, rf, rf_src, source, dq, period)
    con.close()

    print(f"\nDone. Report: {report}\nDatabase: {DB_PATH}\nPower BI files: {BI_DIR}/\nCharts: {CHART_DIR}/")


if __name__ == "__main__":
    main()
