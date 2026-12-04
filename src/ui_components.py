import streamlit as st

NAVY, BLUE, TEAL = "#17324D", "#1769AA", "#169B8C"
CSS = f"""
<style>
.block-container {{padding-top: 1.4rem; max-width: 1400px;}}
h1, h2, h3 {{color: {NAVY};}}
[data-testid="stSidebar"] {{background: #FFFFFF; border-right: 1px solid #E3E8EF;}}
div[data-testid="stMetric"] {{background:#FFFFFF; border:1px solid #E3E8EF; border-radius:8px; padding:10px 14px;}}
div[data-testid="stMetricLabel"] p {{color:#748094; font-size:0.8rem;}}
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
