import os
import sqlite3
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(
    page_title="Purplle · Store Intelligence",
    page_icon="💜",
    layout="wide",
    initial_sidebar_state="collapsed",
)

BASE     = os.path.dirname(os.path.abspath(__file__))
DB_PATH  = os.getenv("DB_PATH",  os.path.join(BASE, "data/events.db"))
POS_CSV  = os.getenv("POS_CSV",  os.path.join(BASE, "data/pos/pos_transactions.csv"))
STORE_IDS = os.getenv("STORE_IDS", "ST1008,STORE_BLR_002").split(",")
STORE_NAMES = {
    "ST1008":        "Brigade Road · Bangalore",
    "STORE_BLR_002": "Store 2 · Bangalore",
}

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Bebas+Neue&family=DM+Sans:wght@300;400;500&family=Space+Mono:wght@400;700&display=swap');
*,*::before,*::after{box-sizing:border-box;margin:0}
.stApp{background:#0a0a0f;background-image:radial-gradient(ellipse 80% 50% at 20% 10%,rgba(147,51,234,0.15) 0%,transparent 60%),radial-gradient(ellipse 60% 40% at 80% 80%,rgba(236,72,153,0.12) 0%,transparent 60%),repeating-linear-gradient(0deg,transparent,transparent 39px,rgba(147,51,234,0.04) 39px,rgba(147,51,234,0.04) 40px),repeating-linear-gradient(90deg,transparent,transparent 39px,rgba(147,51,234,0.04) 39px,rgba(147,51,234,0.04) 40px);font-family:'DM Sans',sans-serif;color:#f0e6ff}
#MainMenu,footer,header{visibility:hidden}
.block-container{padding:1.5rem 2.5rem 3rem;max-width:1400px}
.hero{text-align:center;padding:2rem 0 1.5rem}
.hero-eyebrow{font-family:'Space Mono',monospace;font-size:.7rem;letter-spacing:.35em;text-transform:uppercase;color:#a855f7;margin-bottom:.5rem}
.hero-title{font-family:'Bebas Neue',sans-serif;font-size:clamp(2.5rem,7vw,5.5rem);line-height:.9;background:linear-gradient(135deg,#f0e6ff 0%,#c084fc 40%,#ec4899 70%,#f97316 100%);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;margin-bottom:.4rem}
.hero-sub{font-size:.85rem;font-weight:300;color:rgba(240,230,255,.5);letter-spacing:.05em}
.hero-line{width:80px;height:2px;background:linear-gradient(90deg,#a855f7,#ec4899);margin:1rem auto;border-radius:2px}
.kpi-grid{display:grid;grid-template-columns:repeat(5,1fr);gap:.85rem;margin-bottom:1.5rem}
.kpi-card{background:rgba(255,255,255,.03);border:1px solid rgba(168,85,247,.2);border-radius:14px;padding:1.2rem 1rem;position:relative;overflow:hidden}
.kpi-card::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;background:linear-gradient(90deg,#a855f7,#ec4899);opacity:.6}
.kpi-label{font-family:'Space Mono',monospace;font-size:.58rem;letter-spacing:.15em;text-transform:uppercase;color:rgba(240,230,255,.4);margin-bottom:.6rem}
.kpi-value{font-family:'Bebas Neue',sans-serif;font-size:2rem;line-height:1;background:linear-gradient(135deg,#f0e6ff,#c084fc);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}
.kpi-value.accent{background:linear-gradient(135deg,#f97316,#ec4899);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}
.kpi-sub{font-size:.68rem;color:rgba(240,230,255,.3);margin-top:.25rem;font-weight:300}
.section-header{display:flex;align-items:center;gap:.6rem;margin-bottom:1rem}
.section-title{font-family:'Bebas Neue',sans-serif;font-size:1.3rem;letter-spacing:.05em;color:#f0e6ff}
.section-pill{font-family:'Space Mono',monospace;font-size:.52rem;letter-spacing:.1em;text-transform:uppercase;padding:.18rem .55rem;border-radius:100px;background:rgba(168,85,247,.15);border:1px solid rgba(168,85,247,.3);color:#c084fc}
.fancy-divider{height:1px;background:linear-gradient(90deg,transparent,rgba(168,85,247,.3),transparent);margin:1.5rem 0}
.no-data{text-align:center;padding:1.5rem;color:rgba(240,230,255,.3);font-family:'Space Mono',monospace;font-size:.65rem;letter-spacing:.1em;border:1px dashed rgba(168,85,247,.2);border-radius:12px}
.store-badge{display:inline-block;font-family:'Space Mono',monospace;font-size:.6rem;letter-spacing:.1em;padding:.2rem .7rem;border-radius:100px;background:rgba(168,85,247,.15);border:1px solid rgba(168,85,247,.4);color:#c084fc;margin-bottom:.75rem}
.footer{text-align:center;padding:1.5rem 0 .5rem;font-family:'Space Mono',monospace;font-size:.58rem;letter-spacing:.15em;text-transform:uppercase;color:rgba(240,230,255,.2)}
</style>
""", unsafe_allow_html=True)

PLOTLY = dict(
    paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
    font=dict(family="DM Sans", color="rgba(240,230,255,0.7)", size=11),
    margin=dict(l=10, r=10, t=20, b=10), height=280,
    xaxis=dict(gridcolor="rgba(168,85,247,0.1)", zerolinecolor="rgba(168,85,247,0.15)"),
    yaxis=dict(gridcolor="rgba(168,85,247,0.1)", zerolinecolor="rgba(168,85,247,0.15)"),
    legend=dict(orientation="h", y=1.1, font=dict(size=10)),
)


@st.cache_data
def load_pos():
    try:
        return pd.read_csv(POS_CSV)
    except Exception:
        return None


@st.cache_data
def load_sessions(store_id):
    try:
        conn = sqlite3.connect(DB_PATH)
        df   = pd.read_sql("SELECT * FROM sessions WHERE store_id=?", conn, params=(store_id,))
        conn.close()
        return df
    except Exception:
        return pd.DataFrame()


@st.cache_data
def load_events(store_id):
    try:
        conn = sqlite3.connect(DB_PATH)
        df   = pd.read_sql("SELECT * FROM raw_events WHERE store_id=?", conn, params=(store_id,))
        conn.close()
        return df
    except Exception:
        return pd.DataFrame()


def compute_metrics(store_id):
    sessions = load_sessions(store_id)
    pos      = load_pos()

    if len(sessions) == 0:
        return None

    cust = sessions[sessions["is_staff"] == 0]
    unique_vis  = cust["visitor_id"].nunique()
    total_sess  = len(cust)
    staff_n     = len(sessions[sessions["is_staff"] == 1])
    dwells      = cust["dwell_seconds"].dropna()
    avg_dwell   = round(dwells.mean(), 1) if len(dwells) > 0 else 0
    purchased   = cust["purchased"].sum()
    conversion  = round(purchased / unique_vis, 4) if unique_vis > 0 else 0.0
    reached_fl  = cust["reached_floor"].sum()
    reached_bi  = cust["reached_billing"].sum()

    gmv = 0.0; invoices = 0
    if pos is not None and "store_id" in pos.columns:
        sp = pos[pos["store_id"] == store_id]
        gmv      = sp["total_amount"].sum()
        invoices = sp["order_id"].nunique()

    return {
        "unique_visitors":  unique_vis,
        "total_sessions":   total_sess,
        "staff_filtered":   staff_n,
        "avg_dwell":        avg_dwell,
        "conversion":       conversion,
        "purchased":        int(purchased),
        "reached_floor":    int(reached_fl),
        "reached_billing":  int(reached_bi),
        "gmv":              round(gmv, 2),
        "invoices":         invoices,
    }


def compute_heatmap(store_id):
    events = load_events(store_id)
    if len(events) == 0:
        return pd.DataFrame()
    zone_evts = events[events["zone_name"].notna() & (events["is_staff"] == 0)]
    if len(zone_evts) == 0:
        return pd.DataFrame()
    grouped = zone_evts.groupby("zone_name").agg(
        visits=("visitor_id", "nunique"),
        avg_dwell=("dwell_seconds", "mean")
    ).reset_index().sort_values("visits", ascending=False)
    max_v = grouped["visits"].max() or 1
    grouped["normalized_score"] = round(grouped["visits"] / max_v * 100, 1)
    grouped["avg_dwell"] = grouped["avg_dwell"].fillna(0).round(1)
    return grouped


# ── Hero ──────────────────────────────────────────────────────────────────────
st.markdown("""
<div class="hero">
    <div class="hero-eyebrow">Purplle Tech Challenge 2026 · Round 2</div>
    <div class="hero-title">Store Intelligence</div>
    <div class="hero-sub">Multi-Store Analytics · April 10, 2026</div>
    <div class="hero-line"></div>
    <div style="display:flex;justify-content:center">
        <div style="display:inline-flex;align-items:center;gap:.5rem;padding:.35rem 1rem;border-radius:100px;
                    font-family:'Space Mono',monospace;font-size:.62rem;letter-spacing:.1em;text-transform:uppercase;
                    border:1px solid rgba(74,222,128,.3);background:rgba(34,197,94,.08);color:#4ade80">
            <div style="width:6px;height:6px;border-radius:50%;background:#4ade80;animation:pulse 2s infinite"></div>
            SYSTEM LIVE · DATA LOADED
        </div>
    </div>
</div>
<style>@keyframes pulse{{0%,100%{{opacity:1;transform:scale(1)}}50%{{opacity:.5;transform:scale(1.5)}}}}</style>
""", unsafe_allow_html=True)

pos_df = load_pos()
tabs   = st.tabs([f"🏪 {STORE_NAMES.get(s, s)}" for s in STORE_IDS])

for tab, store_id in zip(tabs, STORE_IDS):
    with tab:
        m = compute_metrics(store_id)
        st.markdown(f'<div class="store-badge">{store_id} · {STORE_NAMES.get(store_id,"")}</div>', unsafe_allow_html=True)

        # ── KPIs ──────────────────────────────────────────────────────────
        if m:
            cr_str = f"{m['conversion']*100:.1f}%"
            st.markdown(f"""
            <div class="kpi-grid">
                <div class="kpi-card"><div class="kpi-label">Conversion Rate</div>
                    <div class="kpi-value accent">{cr_str}</div>
                    <div class="kpi-sub">sessions with purchase</div></div>
                <div class="kpi-card"><div class="kpi-label">Unique Visitors</div>
                    <div class="kpi-value">{m['unique_visitors']:,}</div>
                    <div class="kpi-sub">{m['staff_filtered']} staff filtered</div></div>
                <div class="kpi-card"><div class="kpi-label">Total GMV</div>
                    <div class="kpi-value">{"₹{:,.0f}".format(m['gmv']) if m['gmv'] else "—"}</div>
                    <div class="kpi-sub">{m['invoices']} invoices</div></div>
                <div class="kpi-card"><div class="kpi-label">Purchased</div>
                    <div class="kpi-value">{m['purchased']}</div>
                    <div class="kpi-sub">of {m['unique_visitors']} visitors</div></div>
                <div class="kpi-card"><div class="kpi-label">Avg Dwell</div>
                    <div class="kpi-value">{m['avg_dwell']:.0f}<span style="font-size:.9rem;font-family:'DM Sans'">s</span></div>
                    <div class="kpi-sub">per session</div></div>
            </div>
            """, unsafe_allow_html=True)
        else:
            st.markdown('<div class="no-data">No visitor data yet for this store</div>', unsafe_allow_html=True)

        st.markdown('<div class="fancy-divider"></div>', unsafe_allow_html=True)

        col1, col2 = st.columns(2, gap="large")

        # ── Funnel ────────────────────────────────────────────────────────
        with col1:
            st.markdown('<div class="section-header"><div class="section-title">Conversion Funnel</div><div class="section-pill">Session-based</div></div>', unsafe_allow_html=True)
            if m and m["unique_visitors"] > 0:
                stages = ["Entered store", "Browsed floor", "Reached billing", "Completed purchase"]
                counts = [m["unique_visitors"], m["reached_floor"], m["reached_billing"], m["purchased"]]
                fig = go.Figure(go.Funnel(
                    y=stages, x=counts,
                    textinfo="value+percent initial",
                    textfont=dict(family="Space Mono", size=11, color="#f0e6ff"),
                    marker=dict(color=["#9333ea","#a855f7","#c084fc","#ec4899"],
                                line=dict(color="rgba(0,0,0,0.3)", width=1)),
                    connector=dict(line=dict(color="rgba(168,85,247,0.2)", width=1)),
                ))
                fig.update_layout(**PLOTLY)
                st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
            else:
                st.markdown('<div class="no-data">No session data yet</div>', unsafe_allow_html=True)

        # ── Heatmap ───────────────────────────────────────────────────────
        with col2:
            st.markdown('<div class="section-header"><div class="section-title">Zone Heatmap</div><div class="section-pill">Visit frequency</div></div>', unsafe_allow_html=True)
            df_z = compute_heatmap(store_id)
            if len(df_z) > 0:
                fig = go.Figure(go.Bar(
                    x=df_z["zone_name"], y=df_z["visits"],
                    marker=dict(color=df_z["normalized_score"],
                                colorscale=[[0,"#1e1b4b"],[0.5,"#9333ea"],[1,"#ec4899"]],
                                showscale=False),
                    text=df_z["avg_dwell"].apply(lambda v: f"{v:.0f}s"),
                    textposition="outside",
                    textfont=dict(family="Space Mono", size=9, color="rgba(240,230,255,.5)"),
                ))
                layout = {**PLOTLY,
                          "xaxis": dict(gridcolor="rgba(0,0,0,0)"),
                          "yaxis": dict(title="Visits", gridcolor="rgba(168,85,247,.1)")}
                fig.update_layout(**layout)
                st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
            else:
                st.markdown('<div class="no-data">No zone data yet</div>', unsafe_allow_html=True)

        st.markdown('<div class="fancy-divider"></div>', unsafe_allow_html=True)

        col3, col4 = st.columns(2, gap="large")

        # ── Top Brands ────────────────────────────────────────────────────
        with col3:
            st.markdown('<div class="section-header"><div class="section-title">Top Brands by GMV</div><div class="section-pill">POS data</div></div>', unsafe_allow_html=True)
            if pos_df is not None and "brand_name" in pos_df.columns:
                store_pos = pos_df[pos_df["store_id"] == store_id] if "store_id" in pos_df.columns else pos_df
                if len(store_pos) > 0:
                    brands = store_pos.groupby("brand_name")["total_amount"].sum().sort_values(ascending=True).tail(8).reset_index()
                    fig = go.Figure(go.Bar(
                        x=brands["total_amount"], y=brands["brand_name"],
                        orientation="h",
                        text=brands["total_amount"].apply(lambda v: f"₹{v:,.0f}"),
                        textposition="outside",
                        textfont=dict(family="Space Mono", size=9, color="rgba(240,230,255,.6)"),
                        marker=dict(color=brands["total_amount"],
                                    colorscale=[[0,"#581c87"],[.5,"#9333ea"],[1,"#ec4899"]],
                                    showscale=False),
                    ))
                    layout = {**PLOTLY,
                              "xaxis": dict(title="GMV (₹)", gridcolor="rgba(168,85,247,.1)"),
                              "yaxis": dict(gridcolor="rgba(0,0,0,0)")}
                    fig.update_layout(**layout)
                    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
                else:
                    st.markdown(f'<div class="no-data">No POS data for {store_id}</div>', unsafe_allow_html=True)

        # ── Sessions table ────────────────────────────────────────────────
        with col4:
            st.markdown('<div class="section-header"><div class="section-title">Recent Sessions</div><div class="section-pill">Live</div></div>', unsafe_allow_html=True)
            sessions = load_sessions(store_id)
            if len(sessions) > 0:
                df_show = sessions[sessions["is_staff"]==0][["visitor_id","enter_time","dwell_seconds","reached_floor","reached_billing","purchased","is_reentry"]].tail(8).copy()
                df_show.columns = ["Visitor","Enter Time","Dwell(s)","Floor","Billing","Purchased","Re-entry"]
                df_show["Enter Time"] = df_show["Enter Time"].str[:19] if df_show["Enter Time"].dtype == object else df_show["Enter Time"]
                st.dataframe(df_show, use_container_width=True, hide_index=True)
            else:
                st.markdown('<div class="no-data">No sessions yet</div>', unsafe_allow_html=True)

# ── Cross-store comparison ────────────────────────────────────────────────────
st.markdown('<div class="fancy-divider"></div>', unsafe_allow_html=True)
st.markdown('<div class="section-header"><div class="section-title">Cross-Store Comparison</div><div class="section-pill">Both stores</div></div>', unsafe_allow_html=True)

comparison = []
for sid in STORE_IDS:
    m = compute_metrics(sid)
    if m:
        comparison.append({
            "Store": STORE_NAMES.get(sid, sid),
            "Visitors": m["unique_visitors"],
            "GMV": m["gmv"],
            "Conversion %": round(m["conversion"] * 100, 1),
            "Avg Dwell (s)": m["avg_dwell"],
        })

if comparison:
    df_c = pd.DataFrame(comparison)
    ca, cb = st.columns(2, gap="large")
    with ca:
        fig = go.Figure(go.Bar(
            x=df_c["Store"], y=df_c["Visitors"],
            marker=dict(color=["#9333ea","#ec4899"], line=dict(color="rgba(0,0,0,0)")),
            text=df_c["Visitors"], textposition="outside",
            textfont=dict(family="Space Mono", size=11, color="rgba(240,230,255,.7)"),
        ))
        fig.update_layout(**{**PLOTLY, "title": dict(text="Footfall", font=dict(family="Bebas Neue", size=18, color="#f0e6ff"))})
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
    with cb:
        fig = go.Figure(go.Bar(
            x=df_c["Store"], y=df_c["GMV"],
            marker=dict(color=["#7c3aed","#db2777"], line=dict(color="rgba(0,0,0,0)")),
            text=df_c["GMV"].apply(lambda v: f"₹{v:,.0f}"),
            textposition="outside",
            textfont=dict(family="Space Mono", size=11, color="rgba(240,230,255,.7)"),
        ))
        fig.update_layout(**{**PLOTLY, "title": dict(text="GMV", font=dict(family="Bebas Neue", size=18, color="#f0e6ff"))})
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

st.markdown('<div class="footer">✦ &nbsp; Store Intelligence System &nbsp; · &nbsp; Purplle Tech Challenge 2026 &nbsp; · &nbsp; Multi-Store Analytics &nbsp; ✦</div>', unsafe_allow_html=True)