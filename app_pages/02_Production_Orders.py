import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import streamlit as st
from src import database as db
from src.state import init_state, ensure_plan, materials_view
from src.ui_components import inject_css, page_header, kpi_row
from src.orders import routing_steps, validate_order_fields, status_table, eligible_machines
from src.schedule_compare import compare_plans
from src.units import fmt_duration
from src.config import priority_label

init_state(); inject_css(); ss = st.session_state
page_header("Production Orders", "View and manage production orders. User-created orders are kept separate from the source dataset and join the schedule only when you schedule them.")
plan = ensure_plan(); mv = materials_view(plan)
raw, cal, m, set_ = ss.raw, plan["calendar"], plan["metrics"], ss.settings
tb = plan["tables"]; orders = tb["orders_all"]; products = tb["products"]; mp = tb["machine_process_map"]
proc = raw["process"].set_index("Code")["Process"]
st_tab = status_table(orders, m["order_completion"], plan["unscheduled"])
rdy = mv["readiness"].set_index("order_id").readiness
df = orders.merge(st_tab, on="order_id").merge(products[["product_id", "colors", "routing_no"]], on="product_id")
df["material"] = df.order_id.map(rdy).fillna("No material need")
df["Route"] = df.product_id.map(lambda p: " > ".join(proc[x] for x in routing_steps(p, products, raw["routing"])))
conv = set_.priority_convention
if ss.get("ord_msg"):
    getattr(st, ss.ord_msg[0])(ss.ord_msg[1]); ss.ord_msg = None

# ---- impact of the last "Schedule This Order"
imp = ss.get("order_impact")
if imp:
    oid = imp["order_id"]; c = compare_plans(imp["before"], plan, ignore_orders=(oid,))
    mine = plan["schedule"][plan["schedule"].order_id == oid].sort_values("op_seq")
    with st.container(border=True):
        st.markdown(f"**Impact of scheduling order {oid}** (compared with the schedule just before)")
        if mine.empty: st.error("The order has no scheduled operations; see the reasons below.")
        else:
            row = st_tab.set_index("order_id").loc[oid]
            kpi_row([("Planned completion", f"{row.planned_completion:%d %b %Y %H:%M}" if pd.notna(row.planned_completion) else "n/a"),
                     ("Expected delay", fmt_duration(row.expected_delay_min) if pd.notna(row.expected_delay_min) else "n/a"),
                     ("Existing operations moved", c["existing_ops_changed"]), ("Existing orders affected", c["existing_orders_affected"])])
            kpi_row([("Makespan", fmt_duration(c["makespan_after"]), f"{fmt_duration(c['makespan_after'] - c['makespan_before'])} vs before"),
                     ("Total tardiness", fmt_duration(c["tardiness_after"]), f"{fmt_duration(c['tardiness_after'] - c['tardiness_before'])} vs before"),
                     ("Tardy orders", c["tardy_after"], f"{c['tardy_after'] - c['tardy_before']:+d} vs before")])
            st.dataframe(mine[["op_seq", "process_code", "machine_code", "start_time", "end_time", "assignment_source"]], hide_index=True, use_container_width=True)
        u = plan["unscheduled"]; u = u[u.order_id == oid] if len(u) else u
        if len(u): st.error("Operations that could not be scheduled:"); st.dataframe(u, hide_index=True, use_container_width=True)
        if st.button("Dismiss impact"): ss.order_impact = None; st.rerun()

# ---- KPIs
horizon_days = st.sidebar.number_input("Deadline warning window (days from planning start)", 1, 120, 14, key="ord_warn")
due_soon = int((df.due_date <= cal.plan_start + pd.Timedelta(days=horizon_days)).sum())
kpi_row([("Total orders", len(df), f"{(df.origin == 'USER_CREATED').sum()} user-created"),
         ("High-priority orders", int((df.urgency_rank <= 2).sum()), "Critical or High (application priority 5 or 4)"),
         ("Pending orders", int(df.status.isin(["Pending (not scheduled)", "Unscheduled operations"]).sum())),
         ("Approaching deadlines", due_soon, f"Due within {horizon_days} days of {cal.plan_start:%d %b}")])

# ---- filters
f1, f2, f3, f4 = st.columns(4)
q = f1.text_input("Search order ID", "")
prod_f = f2.multiselect("Product", sorted(df.product_id.unique()))
pr_f = f3.multiselect("Assigned priority", sorted(df.priority_assigned.unique(), reverse=True), format_func=priority_label)
st_f = f4.multiselect("Status", sorted(df.status.unique()))
g1, g2 = st.columns(2)
proc_f = g1.multiselect("Requires process", list(proc.index), format_func=lambda c: f"{c} {proc[c]}")
dr = g2.date_input("Due date range", (df.due_date.min().date(), df.due_date.max().date()), key="ord_due")
v = df.copy()
if q.strip(): v = v[v.order_id.astype(str).str.contains(q.strip())]
if prod_f: v = v[v.product_id.isin(prod_f)]
if pr_f: v = v[v.priority_assigned.isin(pr_f)]
if st_f: v = v[v.status.isin(st_f)]
if proc_f: v = v[v.product_id.map(lambda p: set(proc_f) <= set(routing_steps(p, products, raw["routing"])))]
if len(dr) == 2: v = v[(v.due_date.dt.date >= dr[0]) & (v.due_date.dt.date <= dr[1])]
show = v[["order_id", "origin", "product_id", "running_meter", "priority_raw", "priority_assigned", "priority_level", "release_date", "due_date", "Route", "status", "planned_completion", "expected_delay_min"]].copy()
show["expected_delay_min"] = show.expected_delay_min.map(lambda x: fmt_duration(x) if pd.notna(x) else "")
show.columns = ["Order", "Origin", "Product", "Quantity (m)", "Original Prioritas", "Assigned priority", "Priority level", "Release", "Due", "Process sequence", "Status", "Planned completion", "Expected delay"]
show.insert(11, "Material readiness", v.material.values)
st.dataframe(show, hide_index=True, use_container_width=True, height=340)
st.caption(f"{len(v)} of {len(df)} orders shown. Original Prioritas is a dataset value; Priority level is the application field (5 Critical to 1 Lowest).")

# ---- add order
with st.expander("Add production order", expanded=False):
    with st.form("add_order"):
        a1, a2, a3 = st.columns(3)
        prod = a1.selectbox("Product type", sorted(products.product_id), key="new_prod")
        qty = a2.number_input("Quantity (running metres)", 1.0, 5e6, 150000.0, 1000.0)
        pri = a3.selectbox("Priority", [1, 2, 3, 4, 5], index=4, format_func=priority_label)
        st.caption("Application priority scale: 5 Critical, 4 High, 3 Medium, 2 Low, 1 Lowest.")
        b1, b2 = st.columns(2)
        rel = b1.date_input("Release date", (cal.plan_start + pd.Timedelta(days=5)).date())
        due = b2.date_input("Due date", (cal.plan_start + pd.Timedelta(days=15)).date())
        st.caption("Required process sequence: " + " > ".join(proc[x] for x in routing_steps(prod, products, raw["routing"])) + " (set by the product's routing)")
        if st.form_submit_button("Create order", type="primary"):
            errs = validate_order_fields(prod, qty, pri, pd.Timestamp(rel), pd.Timestamp(due), products, raw["routing"], mp, cal.plan_start)
            if errs: st.error("Order not created:\n\n" + "\n".join(f"- {e}" for e in errs))
            else:
                nid = db.add_user_order(prod, qty, pri, rel, due)
                db.log_activity("Production Orders", "Order created", f"order {nid}, product {prod}, priority {pri}")
                ss.ord_msg = ("success", f"Order {nid} created as a user order. Select it below and press Schedule This Order to add it to the schedule."); st.rerun()

# ---- details and actions
st.subheader("Order details")
sel = st.selectbox("Order", df.order_id.tolist(), index=len(df) - 1 if (df.origin == "USER_CREATED").any() else 0, key="ord_sel")
o = df.set_index("order_id").loc[sel]; is_user = o.origin == "USER_CREATED"
steps = routing_steps(o.product_id, products, raw["routing"])
d1, d2 = st.columns(2)
with d1:
    pr = products.set_index("product_id").loc[o.product_id]
    st.markdown(f"**Product {o.product_id}** - {int(pr.colors)} colours, width type {int(pr.width_no)} ({pr['Tipe Press Roll']}), routing {int(pr.routing_no)}")
    st.markdown(f"Quantity {o.running_meter:,.0f} m, due {o.due_date:%d %b %Y}, status **{o.status}**" + (f", planned completion {o.planned_completion:%d %b %Y %H:%M}" if pd.notna(o.planned_completion) else "")
                + (f", expected delay {fmt_duration(o.expected_delay_min)}" if pd.notna(o.expected_delay_min) and o.expected_delay_min > 0 else ""))
    rt = []
    for i, p_ in enumerate(steps, 1):
        opts = eligible_machines(pr.colors, p_, raw["machine"], mp, set_.enforce_colour_limit)
        rt.append({"Step": i, "Process": f"{p_} {proc[p_]}", "Feasible machines": ", ".join(mc for mc, ok in opts if ok) or "none",
                   "Excluded (colour capacity)": ", ".join(mc for mc, ok in opts if not ok)})
    st.dataframe(pd.DataFrame(rt), hide_index=True, use_container_width=True)
with d2:
    cur = plan["schedule"][plan["schedule"].order_id == sel].sort_values("op_seq")
    if cur.empty: st.info("No operations in the current schedule for this order.")
    else: st.dataframe(cur[["op_seq", "process_code", "machine_code", "start_time", "end_time", "assignment_source"]], hide_index=True, use_container_width=True)
    uu = plan["unscheduled"]; uu = uu[uu.order_id == sel] if len(uu) else uu
    if len(uu): st.error("Unscheduled operations and why:"); st.dataframe(uu, hide_index=True, use_container_width=True)

can_schedule = is_user and not o.include_in_schedule
if st.button("Schedule This Order", type="primary", disabled=not can_schedule,
             help="Adds a user-created order to the active scheduling dataset and recalculates the schedule." if can_schedule else "Source orders are always in the active schedule; user orders are added once."):
    ss.order_impact = {"order_id": int(sel), "before": {"schedule": plan["schedule"].copy(), "metrics": dict(m)}}
    db.update_user_order(int(sel), include_in_schedule=1, status=None)
    db.log_activity("Production Orders", "Order scheduled", f"order {sel}")
    st.rerun()

st.markdown("**Material requirements**")
ml = mv["lines"][mv["lines"].order_id == sel]
if ml.empty: st.caption("No material requirements (no BOM line matches this order's routing, or the order is completed).")
else:
    mt = ml.groupby("material_id").agg(required=("qty_open", "sum"), short=("short_qty", "sum"), needed=("need_ts", "min"), state=("state", lambda s: "Covered" if (s == "Covered").all() else s[s != "Covered"].iloc[0])).reset_index()
    mt["available_now"] = mt.material_id.map(mv["stock"].set_index("material_id").available)
    st.dataframe(mt.round({"required": 0, "short": 0, "available_now": 0}).rename(columns={"material_id": "Material", "required": "Open requirement (kg)", "short": "Deficit (kg)", "needed": "First needed", "state": "Supply state", "available_now": "Available now (kg)"}), hide_index=True, use_container_width=True)
    rr = mv["readiness"].set_index("order_id")
    if sel in rr.index: (st.success if rr.loc[sel, "readiness"] == "Ready" else st.warning)(f"Material readiness: {rr.loc[sel, 'readiness']}" + (f" (short: {rr.loc[sel, 'short_materials']})" if rr.loc[sel, "short_materials"] else ""))
with st.expander("Edit order"):
    st.caption("Source orders keep their original workbook values (shown in brackets); edits are stored separately and can be reset." if not is_user else "User-created order: edits update the record directly.")
    e1, e2, e3 = st.columns(3)
    nq = e1.number_input("Quantity (m)" + ("" if is_user else f" [original {o.running_meter_original:,.0f}]"), 1.0, 5e6, float(o.running_meter), 1000.0, key=f"eq_{sel}")
    npri = e2.selectbox("Assigned priority" + ("" if is_user else f" [original Prioritas {int(o.priority_raw)}]"), [1, 2, 3, 4, 5], index=int(o.priority_assigned) - 1, format_func=priority_label, key=f"ep_{sel}")
    nst = e3.selectbox("Status", ["(none)", "In Progress", "Completed"], index=["(none)", "In Progress", "Completed"].index(o.status_manual) if o.status_manual in ("In Progress", "Completed") else 0, key=f"es_{sel}",
                       help="Completed removes the order from scheduling.")
    f1_, f2_ = st.columns(2)
    nrel = f1_.date_input("Release date", o.release_date.date(), key=f"er_{sel}")
    ndue = f2_.date_input("Due date", o.due_date.date(), key=f"ed_{sel}")
    s1, s2 = st.columns(2)
    if s1.button("Save order changes", key="save_ord"):
        errs = validate_order_fields(o.product_id, nq, npri, pd.Timestamp(nrel), pd.Timestamp(ndue), products, raw["routing"], mp, cal.plan_start)
        if errs: st.error("Changes rejected:\n\n" + "\n".join(f"- {e}" for e in errs))
        else:
            stv = None if nst == "(none)" else nst
            if is_user: db.update_user_order(int(sel), running_meter=nq, priority_assigned=npri, release_date=nrel, due_date=ndue, status=stv or "Pending")
            else:
                db.set_order_edit(int(sel), running_meter=nq, release_date=nrel, due_date=ndue, status=stv)
                (db.set_priority_override if npri != int(o.priority_raw) else lambda i, v: db.clear_priority_override(i))(int(sel), npri)
            db.log_activity("Production Orders", "Order edited", f"order {sel}"); ss.ord_msg = ("success", f"Order {sel} updated; the schedule was recalculated."); st.rerun()
    if not is_user and s2.button("Reset to original values", key="reset_ord"):
        db.clear_order_edit(int(sel)); db.clear_priority_override(int(sel)); db.log_activity("Production Orders", "Order edits reset", f"order {sel}")
        ss.ord_msg = ("info", f"Order {sel} restored to its workbook values."); st.rerun()
    if is_user and s2.button("Delete this order", key="del_ord"):
        db.delete_user_order(int(sel)); db.log_activity("Production Orders", "Order deleted", f"order {sel}")
        ss.ord_msg = ("info", f"User order {sel} deleted."); st.rerun()
    if not is_user: st.caption("Source records cannot be deleted.")
