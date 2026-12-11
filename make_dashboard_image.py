"""
Render a clean, shareable one-page dashboard image from the pipeline's SQLite database.

Usage:
    python make_dashboard_image.py                       # reads outputs/portfolio.db, writes docs/dashboard.png
    python make_dashboard_image.py --db other.db --out my_dashboard.png

Run the pipeline (or the Streamlit app) first so the database exists. If the latest
run used simulated data, the footer of the image says so.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

import portfolio_analytics_pipeline as P  # noqa: E402

INK, MUTE, BG, CARD, GRID = "#191919", "#666666", "#f3f4f6", "#ffffff", "#e5e7eb"
RED, BLUE = "#ec4647", "#257de0"
COL = {"SPY": "#257de0", "AAPL": "#f47230", "MSFT": "#00b894", "GLD": "#f2a600", "TLT": "#6a4ce2"}


def load(db: Path):
    con = sqlite3.connect(db)
    px = pd.read_sql("SELECT date, ticker, close FROM fact_price", con, parse_dates=["date"])
    ret = pd.read_sql("SELECT date, ticker, simple_return FROM fact_return", con, parse_dates=["date"])
    run = pd.read_sql("SELECT * FROM run_log ORDER BY run_at DESC LIMIT 1", con).iloc[0]
    con.close()
    prices = px.pivot(index="date", columns="ticker", values="close")[P.TICKERS]
    returns = ret.pivot(index="date", columns="ticker", values="simple_return")[P.TICKERS]
    return prices, returns, run


def render(db: Path, out: Path) -> None:
    prices, returns, run = load(db)
    rf = float(run["risk_free"])
    synthetic = run["data_source"] == "synthetic"

    w = np.repeat(1 / len(P.TICKERS), len(P.TICKERS))
    port = returns.dot(w)
    cum = (1 + port).cumprod()
    dd = (cum - cum.cummax()) / cum.cummax()
    summ, capm = P.asset_summary(returns, rf), P.capm_table(returns, rf)
    v, bt = P.var_cvar(port), P.rolling_var_backtest(port)
    stress = P.stress_tests(returns, capm["beta"], w)
    pa, pv = (1 + port.mean()) ** P.TRADING_DAYS - 1, port.std() * np.sqrt(P.TRADING_DAYS)

    plt.rcParams.update({"font.family": "DejaVu Sans", "axes.edgecolor": GRID, "axes.labelcolor": MUTE,
                         "xtick.color": MUTE, "ytick.color": MUTE, "xtick.labelsize": 8, "ytick.labelsize": 8})
    fig = plt.figure(figsize=(16, 9), dpi=120, facecolor=BG)

    def card(x, y, w_, h):
        fig.add_artist(FancyBboxPatch((x, y), w_, h, boxstyle="round,pad=0,rounding_size=0.006",
                                      transform=fig.transFigure, fc=CARD, ec=GRID, lw=1, zorder=0))

    def panel(x, y, w_, h, title, sub=None):
        card(x, y, w_, h)
        fig.text(x + .012, y + h - .028, title, fontsize=11, fontweight="bold", color=INK, va="center")
        if sub:
            fig.text(x + .012, y + h - .05, sub, fontsize=8, color=MUTE, va="center")
        a = fig.add_axes([x + .02, y + .035, w_ - .04, h - (.115 if sub else .09)])
        a.set_facecolor(CARD)
        for s in ("top", "right"):
            a.spines[s].set_visible(False)
        a.grid(axis="y", color=GRID, lw=.8)
        a.set_axisbelow(True)
        return a

    # header
    fig.add_artist(plt.Rectangle((0, .925), 1, .075, transform=fig.transFigure, fc="#0f172a", zorder=0))
    fig.text(.015, .962, "Portfolio Risk & Performance Analytics", color="white", fontsize=17, fontweight="bold", va="center")
    fig.text(.985, .962, f"Equal-weight: {' · '.join(P.TICKERS)}   |   {returns.index[0]:%d %b %Y} – {returns.index[-1]:%d %b %Y}",
             color="#cbd5e1", fontsize=9, ha="right", va="center")

    # KPI cards
    kpis = [("Annual return", f"{pa:.1%}", "equal-weight portfolio"),
            ("Volatility", f"{pv:.1%}", "annualised"),
            ("Sharpe ratio", f"{(pa - rf) / pv:.2f}", f"risk-free {rf:.2%}"),
            ("Max drawdown", f"{dd.min():.1%}", "peak to trough"),
            ("VaR 99% (1-day)", f"{v['VaR_historical']:.2%}", f"CVaR {v['CVaR_historical']:.2%}")]
    cw = (.976 - 4 * .0085) / 5
    for i, (t, val, s) in enumerate(kpis):
        x = .012 + i * (cw + .0085)
        card(x, .805, cw, .105)
        fig.text(x + .012, .887, t, fontsize=9, color=MUTE, va="center")
        fig.text(x + .012, .848, val, fontsize=21, fontweight="bold", color=INK, va="center")
        fig.text(x + .012, .817, s, fontsize=8, color=MUTE, va="center")

    # growth
    a = panel(.012, .41, .48, .38, "Growth of 100 invested", "Prices indexed to 100 at the start")
    g = prices / prices.iloc[0] * 100
    for t in g:
        a.plot(g.index, g[t], color=COL[t], lw=1.4)
    ends, last, pos = g.iloc[-1].sort_values(), -1e9, {}
    gap = (g.values.max() - g.values.min()) * .06
    for t, val in ends.items():
        pos[t] = max(val, last + gap)
        last = pos[t]
    for t in g:
        a.text(g.index[-1] + pd.Timedelta(days=25), pos[t], t, color=INK, fontsize=8, va="center")
    a.set_xlim(g.index[0], g.index[-1] + pd.Timedelta(days=170))
    a.margins(y=.05)

    # drawdown
    a = panel(.5, .41, .488, .38, "Portfolio drawdown", "Fall from the previous peak (%)")
    a.fill_between(dd.index, dd * 100, 0, color=RED, alpha=.28, lw=0)
    a.plot(dd.index, dd * 100, color=RED, lw=1)

    # correlation
    a = panel(.012, .03, .3, .36, "Correlation of daily returns", "Low or negative = diversifier")
    c = returns.corr()
    a.imshow(c.values, cmap="RdBu_r", vmin=-1, vmax=1, aspect="auto")
    a.set_xticks(range(5)); a.set_xticklabels(c.columns); a.set_yticks(range(5)); a.set_yticklabels(c.columns)
    a.grid(False)
    for s in a.spines.values():
        s.set_visible(False)
    for i in range(5):
        for j in range(5):
            a.text(j, i, f"{c.values[i, j]:.2f}", ha="center", va="center", fontsize=8,
                   color="white" if abs(c.values[i, j]) > .55 else INK)

    # beta
    a = panel(.32, .03, .3, .36, "CAPM beta vs SPY", "Sensitivity to the market (1 = moves with it)")
    b = capm["beta"].sort_values()
    a.barh(b.index, b.values, color=[COL[t] for t in b.index], height=.55)
    a.axvline(1, color=MUTE, ls="--", lw=1)
    a.grid(axis="y", visible=False)
    a.grid(axis="x", color=GRID)
    for i, (t, val) in enumerate(b.items()):
        a.text(val + (.03 if val >= 0 else -.03), i, f"{val:.2f}", va="center",
               ha="left" if val >= 0 else "right", fontsize=8, color=INK)
    a.margins(x=.15)

    # backtest
    verdict = "model rejected" if bt["kupiec_p_value"] <= .05 else "model not rejected"
    a = panel(.628, .03, .36, .36, "VaR backtest (out-of-sample)",
              f"{bt['breaches']} breaches in {bt['observations']:,} days (expected ~{bt['expected_breaches']:.0f}) · "
              f"Kupiec p = {bt['kupiec_p_value']:.3f} ({verdict})")
    s = bt["series"]
    a.plot(s.index, s["ret"] * 100, color="#9ca3af", lw=.6)
    a.plot(s.index, -s["var"] * 100, color=BLUE, lw=1.2)
    a.scatter(s.index[s["breach"]], s["ret"][s["breach"]] * 100, color=RED, s=14, zorder=3)
    a.legend(handles=[Line2D([0], [0], color=BLUE, lw=1.5, label="99% VaR (rolling)"),
                      Line2D([0], [0], marker="o", color="w", markerfacecolor=RED, markersize=6, label="Breach")],
             loc="lower left", fontsize=8, frameon=False)

    src = ("SIMULATED DATA - not real market results" if synthetic
           else "Data: Yahoo Finance via yfinance")
    fig.text(.5, .008, f"{src}  ·  risk-free rate {rf:.2%} ({run['risk_free_source']})  ·  "
                       f"10% market shock ≈ {stress['market_shock_-10pct_loss']:.1%} portfolio loss  ·  not investment advice",
             ha="center", va="bottom", fontsize=8, color=("#b91c1c" if synthetic else MUTE))

    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=120, facecolor=BG)
    print(f"Saved {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="outputs/portfolio.db", type=Path)
    ap.add_argument("--out", default="docs/dashboard.png", type=Path)
    args = ap.parse_args()
    render(args.db, args.out)
