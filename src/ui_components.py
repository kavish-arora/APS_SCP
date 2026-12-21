import streamlit as st
import plotly.graph_objects as go
import plotly.io as pio

NAVY, BLUE, TEAL = "#17324D", "#1769AA", "#169B8C"
PLOTLY_TEMPLATE = "aps_scp"
if PLOTLY_TEMPLATE not in pio.templates:
    pio.templates[PLOTLY_TEMPLATE] = go.layout.Template(
        layout=go.Layout(
            font=dict(family="Inter, Segoe UI, sans-serif", size=12, color=NAVY),
            colorway=[BLUE, TEAL, "#E9A23B", "#D9534F", "#748094"],
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            hoverlabel=dict(bgcolor="#FFFFFF", bordercolor="#E3E8EF", font=dict(color=NAVY)),
            xaxis=dict(showgrid=True, gridcolor="#E8EDF3", zeroline=False, linecolor="#D5DDE6"),
            yaxis=dict(showgrid=False, zeroline=False, linecolor="#D5DDE6"),
            legend=dict(bgcolor="rgba(0,0,0,0)", borderwidth=0),
            margin=dict(l=24, r=16, t=48, b=28),
        )
    )
pio.templates.default = PLOTLY_TEMPLATE
CSS = f"""
<style>
.block-container {{padding-top: 1.4rem; max-width: 1400px;}}
h1, h2, h3 {{color: {NAVY};}}
[data-testid="stSidebar"] {{background: #FFFFFF; border-right: 1px solid #E3E8EF;}}
div[data-testid="stMetric"] {{background:#FFFFFF; border:1px solid #E3E8EF; border-radius:8px; padding:10px 14px;}}
div[data-testid="stMetricLabel"] p {{color:#748094; font-size:0.8rem;}}
div[data-testid="stSidebarContent"] {{
    position:relative; height:100vh; overflow:hidden;
    display:flex; flex-direction:column;
}}
[data-testid="stSidebar"] nav[aria-label="App pages"] {{
    flex:1 1 auto; min-height:0; max-height:calc(100vh - 112px);
    overflow-y:auto !important; padding-bottom:0.4rem;
    overscroll-behavior:contain; scrollbar-width:thin;
    scrollbar-color:#AAB8C6 transparent;
}}
div[data-testid="stSidebarUserContent"] {{
    position:relative; flex:0 0 auto; z-index:1; background:#FFFFFF;
}}
.st-key-sidebar-brand {{
    flex:0 0 auto; margin:0; padding:0.65rem 0.4rem;
    border-top:1px solid #E3E8EF; background:#FFFFFF;
}}
[data-testid="stSidebar"] nav[aria-label="App pages"]::-webkit-scrollbar {{width:8px;}}
[data-testid="stSidebar"] nav[aria-label="App pages"]::-webkit-scrollbar-thumb {{
    background:#AAB8C6; border-radius:4px;
}}
.st-key-sidebar-brand p {{margin:0; color:{NAVY}; font-size:1rem;}}
.st-key-sidebar-brand [data-testid="stCaptionContainer"] p {{
    margin-top:0.15rem; color:#657687; font-size:0.68rem; line-height:1.25;
}}
.st-key-flow-orders [data-testid="stPageLink"],
.st-key-flow-schedule [data-testid="stPageLink"],
.st-key-flow-analysis [data-testid="stPageLink"],
.st-key-flow-control [data-testid="stPageLink"] {{height:100%;}}
.st-key-flow-orders [data-testid="stPageLink"] a,
.st-key-flow-schedule [data-testid="stPageLink"] a,
.st-key-flow-analysis [data-testid="stPageLink"] a,
.st-key-flow-control [data-testid="stPageLink"] a {{
    box-sizing:border-box; display:flex; flex-direction:column; align-items:flex-start;
    width:100%; min-width:0; min-height:182px; padding:18px 20px;
    border:1px solid #CBDCE9; border-radius:12px; background:#F2F7FB;
    color:{NAVY}; text-decoration:none; white-space:normal !important;
}}
.st-key-flow-orders [data-testid="stPageLink"] a:hover,
.st-key-flow-schedule [data-testid="stPageLink"] a:hover,
.st-key-flow-analysis [data-testid="stPageLink"] a:hover,
.st-key-flow-control [data-testid="stPageLink"] a:hover {{
    background:#F2F7FB; border-color:#CBDCE9; box-shadow:none; transform:none;
}}
.st-key-flow-orders [data-testid="stPageLink"] a:focus-visible,
.st-key-flow-schedule [data-testid="stPageLink"] a:focus-visible,
.st-key-flow-analysis [data-testid="stPageLink"] a:focus-visible,
.st-key-flow-control [data-testid="stPageLink"] a:focus-visible {{
    outline:3px solid {NAVY}; outline-offset:3px;
}}
.st-key-flow-orders [data-testid="stPageLink"] a p,
.st-key-flow-schedule [data-testid="stPageLink"] a p,
.st-key-flow-analysis [data-testid="stPageLink"] a p,
.st-key-flow-control [data-testid="stPageLink"] a p {{
    width:100%; max-width:100%; min-width:0; white-space:normal !important;
    overflow-wrap:anywhere; margin-left:0; margin-right:0;
}}
.st-key-flow-orders [data-testid="stPageLink"] a *,
.st-key-flow-schedule [data-testid="stPageLink"] a *,
.st-key-flow-analysis [data-testid="stPageLink"] a *,
.st-key-flow-control [data-testid="stPageLink"] a * {{
    max-width:100%; white-space:normal !important; overflow-wrap:anywhere;
}}
.st-key-flow-orders [data-testid="stPageLink"] a p:first-of-type,
.st-key-flow-schedule [data-testid="stPageLink"] a p:first-of-type,
.st-key-flow-analysis [data-testid="stPageLink"] a p:first-of-type,
.st-key-flow-control [data-testid="stPageLink"] a p:first-of-type {{
    margin:0 0 10px; color:{NAVY}; font-size:1.3rem; font-weight:700;
}}
.st-key-flow-orders [data-testid="stPageLink"] a p:nth-of-type(2),
.st-key-flow-schedule [data-testid="stPageLink"] a p:nth-of-type(2),
.st-key-flow-analysis [data-testid="stPageLink"] a p:nth-of-type(2),
.st-key-flow-control [data-testid="stPageLink"] a p:nth-of-type(2) {{
    margin:0; color:#485A6A; font-size:0.9rem; line-height:1.5;
}}
.st-key-flow-orders [data-testid="stPageLink"] a p:last-of-type,
.st-key-flow-schedule [data-testid="stPageLink"] a p:last-of-type,
.st-key-flow-analysis [data-testid="stPageLink"] a p:last-of-type,
.st-key-flow-control [data-testid="stPageLink"] a p:last-of-type {{
    margin-top:auto; padding-top:14px; font-size:0.9rem; font-weight:700;
}}
.st-key-flow-orders [data-testid="stPageLink"] a p:last-of-type,
.st-key-flow-schedule [data-testid="stPageLink"] a p:last-of-type,
.st-key-flow-analysis [data-testid="stPageLink"] a p:last-of-type,
.st-key-flow-control [data-testid="stPageLink"] a p:last-of-type {{color:#1769AA;}}
.badge {{display:inline-block; padding:2px 8px; border-radius:10px; font-size:0.75rem; font-weight:600;}}
.badge-real {{background:#E3F4EC; color:#269B70;}} .badge-warn {{background:#FCF1DD; color:#B87A12;}} .badge-bad {{background:#F9E1E0; color:#D9534F;}}
</style>"""


def inject_css(): st.markdown(CSS, unsafe_allow_html=True)


def page_header(title, description):
    st.title(title); st.caption(description)


def badge(text, kind="real"):
    return f'<span class="badge badge-{kind}">{text}</span>'


def kpi_row(items):
    cols = st.columns(len(items))
    for c, (label, value, *help_) in zip(cols, items):
        c.metric(label, value, help=help_[0] if help_ else None)
