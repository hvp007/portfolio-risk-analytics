"""
Streamlit dashboard for the Portfolio Risk & Performance Analytics pipeline.

Run locally:   streamlit run app.py
The app reuses the pipeline module: collect -> clean -> SQLite -> analyse, then
presents the results as an interactive dashboard.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import portfolio_analytics_pipeline as P

st.set_page_config(page_title="Portfolio Risk Analytics", page_icon="📈", layout="wide")

COLORS = {"SPY": "#257de0", "AAPL": "#f47230", "MSFT": "#00b894", "GLD": "#f2a600", "TLT": "#6a4ce2"}
RED = "#ec4647"


# --------------------------------------------------------------------------- #
# Data layer (cached): collect -> clean -> SQLite -> read back with SQL
# --------------------------------------------------------------------------- #
@st.cache_data(show_spinner="Collecting and processing data...", ttl=6 * 3600)
def load_data(start: str, demo: bool):
    if demo:
        prices, source = P.simulate_prices(start), "synthetic"
        rf, rf_src = P.DEFAULT_RISK_FREE, "default assumption (demo mode)"
    else:
        prices, source = P.fetch_prices_api(start), "yfinance"
        rf, rf_src = P.scrape_risk_free_rate()
    prices, dq = P.clean_and_validate(prices)
    con = P.load_to_sqlite(prices, source, rf, rf_src, dq)
    ret_long = pd.read_sql("SELECT date, ticker, simple_return FROM fact_return", con, parse_dates=["date"])
    monthly = pd.read_sql("SELECT * FROM vw_monthly_returns", con)
    con.close()
    returns = ret_long.pivot(index="date", columns="ticker", values="simple_return")[P.TICKERS]
    return prices, returns, monthly, rf, rf_src, source, dq


def card(col, label, value, help_=None):
    col.metric(label, value, help=help_)


# --------------------------------------------------------------------------- #
# Sidebar
# --------------------------------------------------------------------------- #
st.sidebar.title("Controls")
start = st.sidebar.date_input("Data start date", pd.Timestamp("2018-01-01")).strftime("%Y-%m-%d")
demo = st.sidebar.toggle("Demo mode (simulated data)", value=False,
                         help="Uses simulated prices for testing. Not real market results.")
assets = st.sidebar.multiselect("Assets in portfolio", P.TICKERS, default=P.TICKERS)
alpha_pct = st.sidebar.select_slider("VaR confidence", options=[90, 95, 97.5, 99], value=99)
window = st.sidebar.slider("Backtest window (days)", 100, 500, P.BACKTEST_WINDOW, step=50)
if st.sidebar.button("Refresh data"):
    st.cache_data.clear()

if len(assets) < 2:
    st.warning("Select at least two assets.")
    st.stop()

try:
    prices, returns, monthly, rf, rf_src, source, dq = load_data(start, demo)
except Exception as exc:  # noqa: BLE001
    st.error(f"Could not load live market data: {exc}")
    st.info("Turn on **Demo mode** in the sidebar to explore the dashboard with simulated data.")
    st.stop()

if source == "synthetic":
    st.error("DEMO MODE: all figures below come from simulated prices, not real market data.")

# --------------------------------------------------------------------------- #
# Analytics on the selected assets
# --------------------------------------------------------------------------- #
alpha = 1 - alpha_pct / 100
r = returns[assets]
w = np.repeat(1 / len(assets), len(assets))
port = r.dot(w).rename("portfolio")
cum = (1 + port).cumprod()
dd = (cum - cum.cummax()) / cum.cummax()
ann_ret = (1 + port.mean()) ** P.TRADING_DAYS - 1
ann_vol = port.std() * np.sqrt(P.TRADING_DAYS)
summary = P.asset_summary(r, rf)
capm = P.capm_table(returns, rf).loc[assets]   # always regressed against SPY
vars_ = P.var_cvar(port, alpha)
bt = P.rolling_var_backtest(port, window, alpha)
stress = P.stress_tests(r, capm["beta"], w)

# --------------------------------------------------------------------------- #
# Header + KPI row
# --------------------------------------------------------------------------- #
st.title("Portfolio Risk & Performance Analytics")
st.caption(
    f"Equal-weight portfolio of {', '.join(assets)}  |  {r.index[0]:%d %b %Y} to {r.index[-1]:%d %b %Y}  |  "
    f"risk-free {rf:.2%} ({rf_src})"
)

k = st.columns(5)
card(k[0], "Annual return", f"{ann_ret:.1%}")
card(k[1], "Volatility", f"{ann_vol:.1%}", "Annualised standard deviation of daily returns")
card(k[2], "Sharpe ratio", f"{(ann_ret - rf) / ann_vol:.2f}", "Return above the risk-free rate per unit of volatility")
card(k[3], "Max drawdown", f"{dd.min():.1%}", "Largest fall from a previous peak")
card(k[4], f"VaR {alpha_pct:g}% (1-day)", f"{vars_['VaR_historical']:.2%}",
     f"On 1 day in {round(1 / alpha)} the portfolio is expected to lose at least this much. "
     f"Average loss on those days (CVaR): {vars_['CVaR_historical']:.2%}")

tab1, tab2, tab3, tab4, tab5 = st.tabs(["Overview", "Risk", "Model check", "Assets", "Data & method"])

# --------------------------------------------------------------------------- #
# Overview
# --------------------------------------------------------------------------- #
with tab1:
    g = (prices[assets] / prices[assets].iloc[0] * 100).loc[r.index[0]:]
    fig = px.line(g, color_discrete_map=COLORS, title="Growth of 100 invested")
    fig.update_layout(legend_title_text="", yaxis_title="Value", xaxis_title="", hovermode="x unified")
    st.plotly_chart(fig, width="stretch")

    m = monthly[monthly["ticker"].isin(assets)].pivot(index="ticker", columns="month", values="monthly_return_pct")
    m = m.iloc[:, -24:]
    hm = px.imshow(m, color_continuous_scale="RdBu", color_continuous_midpoint=0, aspect="auto",
                   title="Monthly returns, last 24 months (%)", text_auto=".1f")
    st.plotly_chart(hm, width="stretch")

# --------------------------------------------------------------------------- #
# Risk
# --------------------------------------------------------------------------- #
with tab2:
    c1, c2 = st.columns(2)
    f = go.Figure(go.Scatter(x=dd.index, y=dd * 100, fill="tozeroy", line=dict(color=RED), name="Drawdown"))
    f.update_layout(title="Portfolio drawdown (%)", yaxis_title="%", hovermode="x unified")
    c1.plotly_chart(f, width="stretch")

    corr = r.corr()
    h = px.imshow(corr, text_auto=".2f", color_continuous_scale="RdBu_r", zmin=-1, zmax=1,
                  title="Correlation of daily returns")
    c2.plotly_chart(h, width="stretch")

    c3, c4 = st.columns(2)
    hist = px.histogram(port * 100, nbins=80, title="Distribution of daily portfolio returns (%)")
    hist.add_vline(x=-vars_["VaR_historical"] * 100, line_color=RED, line_dash="dash",
                   annotation_text=f"VaR {alpha_pct:g}%")
    hist.update_layout(showlegend=False, xaxis_title="Daily return (%)")
    c3.plotly_chart(hist, width="stretch")

    c4.subheader("Stress scenarios")
    c4.metric("Market falls 10%", f"{stress['market_shock_-10pct_loss']:.1%} portfolio loss",
              help="Beta-weighted: each asset's loss = beta x -10%.")
    c4.metric("Volatility if correlations jump to 0.9",
              f"{stress['high_correlation_vol']:.1%}", f"{stress['high_correlation_vol'] - stress['base_portfolio_vol']:+.1%} vs now",
              delta_color="inverse")
    c4.table(pd.DataFrame({
        "Historical VaR": [f"{vars_['VaR_historical']:.2%}"],
        "Normal-model VaR": [f"{vars_['VaR_parametric']:.2%}"],
        "CVaR (avg loss beyond VaR)": [f"{vars_['CVaR_historical']:.2%}"],
    }, index=[f"{alpha_pct:g}% 1-day"]))

# --------------------------------------------------------------------------- #
# Model check
# --------------------------------------------------------------------------- #
with tab3:
    s = bt["series"]
    st.markdown(
        f"Each day's VaR uses only the previous **{window} days**, then is compared with that day's actual return "
        "(out-of-sample). If the model is right, breaches should occur on about "
        f"{alpha:.0%} of days."
    )
    c = st.columns(4)
    c[0].metric("Days tested", f"{bt['observations']:,}")
    c[1].metric("Breaches", bt["breaches"], f"expected ~{bt['expected_breaches']}", delta_color="off")
    c[2].metric("Kupiec p-value", f"{bt['kupiec_p_value']:.3f}")
    c[3].metric("Verdict", "Acceptable" if bt["kupiec_p_value"] > 0.05 else "Rejected")

    f = go.Figure()
    f.add_trace(go.Scatter(x=s.index, y=s["ret"] * 100, mode="lines", line=dict(color="#9ca3af", width=1), name="Daily return"))
    f.add_trace(go.Scatter(x=s.index, y=-s["var"] * 100, mode="lines", line=dict(color="#257de0", width=1.5), name="VaR (rolling)"))
    br = s[s["breach"]]
    f.add_trace(go.Scatter(x=br.index, y=br["ret"] * 100, mode="markers", marker=dict(color=RED, size=7), name="Breach"))
    f.update_layout(title="VaR backtest", yaxis_title="Daily return (%)", hovermode="x unified")
    st.plotly_chart(f, width="stretch")
    st.caption("A p-value above 0.05 means the number of breaches is consistent with the chosen confidence level. "
               "Below 0.05, the model is mis-calibrated (too few or too many breaches).")

# --------------------------------------------------------------------------- #
# Assets
# --------------------------------------------------------------------------- #
with tab4:
    c1, c2 = st.columns(2)
    b = capm["beta"].sort_values()
    bf = px.bar(b, orientation="h", title=f"CAPM beta vs {P.MARKET}", color=b.index, color_discrete_map=COLORS)
    bf.add_vline(x=1, line_dash="dash", line_color="grey")
    bf.update_layout(showlegend=False, xaxis_title="Beta (1 = moves with market)", yaxis_title="")
    c1.plotly_chart(bf, width="stretch")

    sh = summary["sharpe"].sort_values()
    sf = px.bar(sh, orientation="h", title="Sharpe ratio", color=sh.index, color_discrete_map=COLORS)
    sf.update_layout(showlegend=False, yaxis_title="", xaxis_title="Sharpe")
    c2.plotly_chart(sf, width="stretch")

    rv = px.scatter(summary.reset_index().rename(columns={"index": "ticker"}), x="annual_volatility", y="annual_return",
                    text="ticker", color="ticker", color_discrete_map=COLORS, title="Risk vs return")
    rv.update_traces(textposition="top center", marker_size=11)
    rv.update_layout(showlegend=False, xaxis_tickformat=".0%", yaxis_tickformat=".0%")
    st.plotly_chart(rv, width="stretch")

    table = summary.join(capm[["beta", "alpha_annual", "r_squared"]])
    st.dataframe(table.style.format({
        "annual_return": "{:.1%}", "annual_volatility": "{:.1%}", "sharpe": "{:.2f}", "max_drawdown": "{:.1%}",
        "skew": "{:.2f}", "excess_kurtosis": "{:.2f}", "beta": "{:.2f}", "alpha_annual": "{:.1%}", "r_squared": "{:.2f}",
    }), width="stretch")
    st.download_button("Download metrics (CSV)", table.to_csv().encode(), "asset_metrics.csv", "text/csv")

# --------------------------------------------------------------------------- #
# Data & method
# --------------------------------------------------------------------------- #
with tab5:
    st.subheader("Data quality log")
    st.write(dq)
    st.subheader("Method")
    st.markdown(
        f"""
- **Source:** {source}; risk-free rate: {rf_src}.
- **Storage:** prices and returns are loaded into SQLite, then read back with SQL for analysis.
- **CAPM beta:** OLS regression of daily excess returns on {P.MARKET} excess returns.
- **VaR / CVaR:** historical and normal-model estimates on the equal-weight portfolio.
- **Backtest:** out-of-sample rolling VaR with the Kupiec proportion-of-failures test.
- **Stress tests:** a -10% market shock (beta-weighted) and a correlation shock (all pairwise correlations set to 0.9).
- **Limitations:** equal weights, daily rebalancing, no costs; descriptive only, not investment advice.
"""
    )
