import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import plotly.express as px
import streamlit as st
from src.state import init_state, ensure_plan, materials_view
from src.ui_components import inject_css, page_header, kpi_row
from src.delivery import delivery_table
from src import kpi_report as kr
from src.exports import to_csv_bytes, to_excel_bytes

init_state(); inject_css(); ss = st.session_state
page_header("KPI Analytics", "Operational performance of the current plan. The dataset has no history, so figures describe the current plan, not trends.")
plan = ensure_plan(); mv = materials_view(plan); raw = ss.raw
orders = plan["tables"]["orders_all"]; D = delivery_table(orders, plan["metrics"]["order_completion"], mv["readiness"])
pn = raw["process"].set_index("Code")["Process"].to_dict(); mn = raw["machine"].set_index("Code")["Machine Name"].to_dict()
pk, wl = kr.production_kpis(orders, plan, pn); mt = kr.machine_table(plan, mn); sk = kr.scheduling_kpis(plan, orders); ik = kr.inventory_kpis(mv); dk = kr.delivery_kpis(D)
L = dict(height=330, margin=dict(l=0, r=0, t=40, b=0), plot_bgcolor="#FFFFFF")
tabs = st.tabs(["Production KPIs", "Machine KPIs", "Scheduling KPIs", "Inventory KPIs", "Delivery KPIs"])
with tabs[0]:
    kpi_row([(k, f"{v:,.0f}") for k, v in pk.items()])
    pr = orders.assign(level=orders.priority_level).groupby("level").size().reset_index(name="orders")
    a, b = st.columns(2)
    a.plotly_chart(px.bar(wl, x="Workload (h)", y="Process", orientation="h", title="Production workload by process (h)", color_discrete_sequence=["#1769AA"]).update_layout(**L), use_container_width=True)
    b.plotly_chart(px.bar(pr, x="level", y="orders", title="Production distribution by priority", color_discrete_sequence=["#169B8C"]).update_layout(xaxis_title=None, **L), use_container_width=True)
with tabs[1]:
    st.caption("Machine utilisation only. OEE is not reported: it needs availability, performance and quality data the dataset does not contain.")
    kpi_row([("Average utilisation", f"{sk['Average schedule utilisation']:.0%}"), ("Busy time (h)", f"{mt['Busy (h)'].sum():,.0f}"), ("Available time (h)", f"{mt['Available (h)'].sum():,.0f}"), ("Idle in horizon (h)", f"{mt['Idle in horizon (h)'].sum():,.0f}")])
    st.dataframe(mt.round(2), hide_index=True, use_container_width=True)
    st.plotly_chart(px.bar(mt.assign(U=mt.Utilisation * 100), x="Machine", y="U", title="Machine comparison: utilisation (%)", color_discrete_sequence=["#169B8C"]).update_layout(yaxis_title=None, **L), use_container_width=True)
with tabs[2]:
    kpi_row([(k, f"{v:.1f}" if isinstance(v, float) and "utilisation" not in k.lower() else (f"{v:.0%}" if isinstance(v, float) else v)) for k, v in list(sk.items())[:4]])
    kpi_row([(k, f"{v:.1f}" if isinstance(v, float) and "utilisation" not in k.lower() else (f"{v:.0%}" if isinstance(v, float) else v)) for k, v in list(sk.items())[4:]])
    st.caption("Makespan: first start to last completion. Flow time: release to completion. Tardiness: completion after due date. Imbalance: standard deviation of machine workloads.")
    res = ss.get("opt_results")
    if res:
        from src.optimisation import comparison_table
        ct = comparison_table(res); ct = (ct[["makespan_min", "total_tardiness_min", "imbalance_std_min", "avg_util"]] / [1440, 1440, 60, 0.01]).round(1)
        ct.columns = ["Makespan (d)", "Tardiness (d)", "Imbalance (h)", "Avg util %"]; st.markdown("**Algorithm comparison** (from Schedule Optimisation)"); st.dataframe(ct, use_container_width=True)
    else: st.info("Run Compare all rules on the Schedule Optimisation page to add the algorithm comparison here.")
with tabs[3]:
    kpi_row([(k, f"{v:,.0f}") for k, v in ik.items()])
    st.plotly_chart(px.bar(mv["stock"], x="material_id", y=["on_hand", "reserved", "available"], barmode="group", title="Inventory health (kg)").update_layout(xaxis_title=None, yaxis_title=None, legend_title=None, **L), use_container_width=True)
    st.caption("Material data is simulated demonstration data.")
with tabs[4]:
    kpi_row([(k, f"{v:,.0f}" if "days" not in k else f"{v:,.1f}") for k, v in dk.items()])
    st.plotly_chart(px.pie(D.status.value_counts().reset_index(), names="status", values="count", hole=.5, title="Orders by delivery status").update_layout(**L), use_container_width=True)

sheets = {"Production": kr.as_frame(pk), "Production workload": wl, "Machines": mt, "Scheduling": kr.as_frame(sk), "Inventory": kr.as_frame(ik), "Delivery KPIs": kr.as_frame(dk), "Delivery orders": D}
st.subheader("Export")
e1, e2, e3 = st.columns([1, 1, 2])
e1.download_button("KPI report (Excel)", to_excel_bytes(sheets), "kpi_report.xlsx")
which = e3.selectbox("CSV table", list(sheets), label_visibility="collapsed")
e2.download_button("Selected table (CSV)", to_csv_bytes(sheets[which]), f"{which.lower().replace(' ', '_')}.csv", "text/csv")
