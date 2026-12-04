import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import plotly.express as px
import streamlit as st
from src.state import init_state, ensure_plan, materials_view
from src.ui_components import inject_css, page_header, kpi_row
from src.delivery import delivery_table
from src.config import PRIORITY_COLOURS, PRIORITY_ORDER, priority_label
from src.units import fmt_duration

init_state(); inject_css(); ss = st.session_state
page_header("Delivery Management", "How the schedule affects order completion and due dates. No transport or routing data exists, so none is simulated.")
plan = ensure_plan(); mv = materials_view(plan)
c1, c2 = st.columns(2)
risk_days = c1.number_input("At-risk threshold (days of slack)", 0.0, 60.0, 2.0, 0.5)
mat_risk = c2.checkbox("Count material shortage as delivery risk", False, help="Off: risk comes from the schedule only. On: orders short of material are also At Risk.")
D = delivery_table(plan["tables"]["orders_all"], plan["metrics"]["order_completion"], mv["readiness"], risk_days, mat_risk)
SC = {"On Track": "#269B70", "At Risk": "#E9A23B", "Delayed": "#D9534F", "Completed": "#1769AA"}
kpi_row([("Total orders", len(D)), ("Orders completed", int((D.status == "Completed").sum())), ("Orders pending", int((D.status != "Completed").sum())),
         ("Orders at delivery risk", int(D.status.isin(["At Risk", "Delayed"]).sum()), f"{int((D.status == 'Delayed').sum())} already delayed")])

f1, f2 = st.columns(2)
q = f1.text_input("Search order ID"); stf = f2.multiselect("Delivery status", list(SC))
v = D.copy()
if q.strip(): v = v[v.order_id.astype(str).str.contains(q.strip())]
if stf: v = v[v.status.isin(stf)]
show = v[["order_id", "product_id", "running_meter", "priority_level", "due_date", "planned_completion", "slack_days", "expected_delay_min", "status", "reason", "material_readiness"]].copy()
show["expected_delay_min"] = show.expected_delay_min.map(lambda x: fmt_duration(x) if pd.notna(x) else "")
show["slack_days"] = show.slack_days.round(1)
show.columns = ["Order", "Product", "Quantity (m)", "Priority", "Due date", "Planned completion", "Slack (d)", "Expected delay", "Delivery status", "Why", "Material readiness"]
st.dataframe(show, hide_index=True, use_container_width=True, height=300)

L = dict(height=320, margin=dict(l=0, r=0, t=40, b=0), plot_bgcolor="#FFFFFF")
a, b = st.columns(2)
a.plotly_chart(px.pie(D.status.value_counts().reset_index(), names="status", values="count", hole=.5, color="status", color_discrete_map=SC, title="Orders by delivery status").update_layout(**L), use_container_width=True)
dl = D[D.status == "Delayed"]
b.plotly_chart(px.bar(dl.groupby("priority_level").size().reindex(PRIORITY_ORDER).fillna(0).reset_index(name="n"), x="priority_level", y="n", color="priority_level", color_discrete_map=PRIORITY_COLOURS, title="Delayed orders by priority")
               .update_layout(showlegend=False, xaxis_title=None, yaxis_title=None, **L), use_container_width=True)
t = D.dropna(subset=["planned_completion"]).sort_values("planned_completion")
c, d = st.columns(2)
fig = px.scatter(t.assign(o=t.order_id.astype(str)), x="planned_completion", y="o", color="status", color_discrete_map=SC, title="Expected completion (dots) against due date (bars)")
fig.add_scatter(x=t.due_date, y=t.order_id.astype(str), mode="markers", marker=dict(symbol="line-ns", size=9, color="#17324D"), name="Due date")
c.plotly_chart(fig.update_layout(yaxis=dict(type="category", title=None, showticklabels=False), xaxis_title=None, **{**L, "height": 420}), use_container_width=True)
d.plotly_chart(px.histogram(t, x="planned_completion", nbins=20, title="Production completion distribution", color_discrete_sequence=["#1769AA"]).update_layout(xaxis_title=None, yaxis_title="Orders", **{**L, "height": 420}), use_container_width=True)

st.subheader("Order detail")
sel = st.selectbox("Order", D.order_id.tolist(), key="dl_sel"); r = D.set_index("order_id").loc[sel]
kpi_row([("Status", r.status), ("Required by", f"{r.due_date:%d %b %Y}"), ("Planned completion", f"{r.planned_completion:%d %b %Y %H:%M}" if pd.notna(r.planned_completion) else "n/a"),
         ("Slack", f"{r.slack_days:.1f} d" if pd.notna(r.slack_days) else "n/a"), ("Expected delay", fmt_duration(r.expected_delay_min) if pd.notna(r.expected_delay_min) else "n/a")])
st.caption(f"{r.reason or 'On schedule'}. Priority {priority_label(r.priority_assigned)}. Material readiness: {r.material_readiness}.")
ops = plan["schedule"][plan["schedule"].order_id == sel].sort_values("op_seq")
if len(ops): st.dataframe(ops[["op_seq", "process_code", "machine_code", "start_time", "end_time"]], hide_index=True, use_container_width=True)
