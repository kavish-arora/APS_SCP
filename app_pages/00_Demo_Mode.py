import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import plotly.express as px
import streamlit as st
from src import demo, procurement as proc, database as db
from src.state import init_state, ensure_plan
from src.ui_components import inject_css, page_header, kpi_row, badge
from src.scheduling_rules import RULE_LABELS, RULES
from src.resource_impact import impact_preview
from src.charts import gantt_figure
from src.units import fmt_duration

init_state(); inject_css(); ss = st.session_state
page_header("Guided Demo", "Three scripted scenarios for presentation. Demos run on copies and in memory: your orders, schedule, stock and settings are not changed.")
plan = ensure_plan(); raw = ss.raw
names = raw["machine"].set_index("Code")["Machine Name"].to_dict(); pn = raw["process"].set_index("Code")["Process"].to_dict()
st.markdown(badge("Demo mode: live data untouched", "real"), unsafe_allow_html=True)
if st.button("Reset demo"):
    demo.drop_sandbox(ss.get("sandbox")); [ss.pop(k, None) for k in ("sandbox", "d1", "d2", "d3_step", "d3_mat")]; st.rerun()
t1, t2, t3 = st.tabs(["Demo 1  Normal scheduling", "Demo 2  Machine breakdown", "Demo 3  Shortage and procurement"])

with t1:
    st.markdown("**Step 1: choose orders and an algorithm. Step 2: generate. The schedule, machine allocation and utilisation appear below.**")
    ids = raw["order"]["No"].tolist()
    sel = st.multiselect("Production orders", ids, default=ids[:12], key="d1_orders")
    rule = st.selectbox("Scheduling algorithm", RULES, format_func=RULE_LABELS.get, key="d1_rule", index=2)
    if st.button("Generate schedule", type="primary", key="d1_go"):
        if not sel: st.error("Select at least one order.")
        else: ss.d1 = demo.demo1_plan(raw, ss.settings, rule, sel)
    p = ss.get("d1")
    if p is not None and not p["schedule"].empty:
        m = p["metrics"]
        kpi_row([("Orders scheduled", p["schedule"].order_id.nunique()), ("Operations", len(p["schedule"])), ("Makespan", fmt_duration(m["makespan_calendar_min"])), ("Avg machine utilisation", f"{m['avg_utilisation']:.0%}"), ("Total tardiness", fmt_duration(m["total_tardiness_min"]))])
        st.plotly_chart(gantt_figure(p["schedule"], names, pn), use_container_width=True)
        a, b = st.columns(2)
        alloc = p["schedule"].groupby("machine_code").agg(operations=("operation_id", "count"), hours=("duration_min", lambda s: s.sum() / 60)).round(1).reset_index()
        a.markdown("**Machine allocation**"); a.dataframe(alloc, hide_index=True, use_container_width=True)
        c = m["capacity"]; b.plotly_chart(px.bar(c, x="machine_code", y=c.utilisation_schedule_window * 100, title="Machine utilisation (%)", color_discrete_sequence=["#169B8C"]).update_layout(height=300, margin=dict(l=0, r=0, t=40, b=0), yaxis_title=None, xaxis_title=None), use_container_width=True)

with t2:
    st.markdown("**A machine goes down. The scheduler is re-run with the breakdown applied, and the revised plan is compared with the original.**")
    cap = plan["metrics"]["capacity"]; default = cap.sort_values("busy_min_total", ascending=False).machine_code.iloc[0]
    b1, b2, b3 = st.columns(3)
    mch = b1.selectbox("Machine that fails", list(names), index=list(names).index(default), format_func=lambda c: f"{c} {names[c]}", key="d2_m")
    day = b2.number_input("Breakdown starts (days after planning start)", 0, 90, 5, key="d2_d"); dur = b3.number_input("Duration (days)", 1, 60, 10, key="d2_n")
    if st.button("Simulate breakdown", type="primary", key="d2_go"):
        s0 = plan["calendar"].plan_start + pd.Timedelta(days=int(day))
        ss.d2 = impact_preview(raw, ss.settings, plan, {"type": "downtime", "machine": mch, "start": s0, "end": s0 + pd.Timedelta(days=int(dur)), "reason": "demo"}, ss.rule)
    r = ss.get("d2")
    if r is not None:
        s = r["summary"]
        kpi_row([("Affected operations", s["ops_directly_affected"]), ("Reassigned or moved", s["ops_changed"]), ("Original makespan", fmt_duration(s["makespan_before"])),
                 ("Revised makespan", fmt_duration(s["makespan_after"]), f"{fmt_duration(s['makespan_after'] - s['makespan_before'])}"), ("Unscheduled", s["unscheduled_after"])])
        tb = r["table"]
        if len(tb): st.dataframe(tb[tb.directly_affected].drop(columns=["operation_id", "directly_affected"]) if tb.directly_affected.any() else tb.drop(columns="operation_id"), hide_index=True, use_container_width=True, height=240)
        st.markdown("**Revised schedule**"); st.plotly_chart(gantt_figure(r["scenario"]["schedule"], names, pn), use_container_width=True)

with t3:
    st.markdown("**Stock falls, MRP flags a shortage, a purchase order is raised and received, and availability recovers. Work happens on a sandbox copy of the database.**")
    mats = ["RM-PET", "RM-ADH", "RM-INK", "RM-PE", "RM-RESIN"]
    step = ss.get("d3_step", 0)
    c1, c2 = st.columns([1, 2])
    mat = c1.selectbox("Material", mats, key="d3_mat_sel", disabled=step > 0)
    if step == 0:
        qty = c2.number_input("Stock after the incident (kg)", 0.0, 1e9, 20000.0, 1000.0, key="d3_qty")
        if st.button("1  Reduce stock", type="primary"):
            ss.sandbox = demo.make_sandbox(); ss.d3_mat = mat
            demo.sandbox_reduce_stock(mat, qty, ss.sandbox); ss.d3_step = 1; st.rerun()
    sb, mt = ss.get("sandbox"), ss.get("d3_mat")
    if sb and step >= 1:
        mv = demo.sandbox_materials(raw, plan, sb); S = mv["summary"].set_index("material_id"); stock = mv["stock"].set_index("material_id")
        st.markdown(f"**Stock of {mt}:** {stock.loc[mt, 'on_hand']:,.0f} kg on hand, status **{stock.loc[mt, 'status']}**.")
        sh = [a for a in mv["alerts"] if mt in a[1]]
        for sev, text in sh: getattr(st, sev)(text)
        st.markdown("**MRP calculation**"); st.dataframe(S.loc[[mt], ["gross_requirement", "on_hand", "reserved", "safety_stock", "scheduled_receipts", "net_requirement", "peak_deficit", "planned_qty", "supplier", "lead_time_days"]].round(0), use_container_width=True)
        if step == 1 and st.button("2  Generate purchase recommendation", type="primary"):
            n = demo.sandbox_generate_po(mv, sb); ss.d3_step = 2; st.rerun()
        pos = proc.purchase_orders(sb)
        if step >= 2: st.dataframe(pos[pos.material_id == mt][["po_id", "material_id", "supplier_id", "qty", "order_date", "expected_date", "status", "data_source"]], hide_index=True, use_container_width=True)
        if step == 2 and not pos[pos.material_id == mt].empty and st.button("3  Create the purchase order and record its receipt", type="primary"):
            po = pos[pos.material_id == mt].iloc[0]; demo.sandbox_receive(po.po_id, sb, mv["as_of"]); ss.d3_step = 3; st.rerun()
        if step == 2 and pos[pos.material_id == mt].empty: st.info("MRP found no shortage for this material, so no purchase is recommended. Reset and lower the stock further.")
        if step >= 3:
            st.success(f"Receipt recorded. {mt} now has {stock.loc[mt, 'on_hand']:,.0f} kg on hand (status {stock.loc[mt, 'status']}); the shortage is {'cleared' if S.loc[mt, 'status'] == 'OK' else 'reduced'}.")
    st.caption("The sandbox is a copy of the database. Reset demo deletes it; the live inventory is never changed.")
