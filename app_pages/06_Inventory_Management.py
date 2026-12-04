import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from src import database as db, inventory as inv, data_registry as reg
from src.state import init_state, ensure_plan, materials_view
from src.ui_components import inject_css, page_header, kpi_row, badge
from src.exports import to_csv_bytes

init_state(); inject_css(); ss = st.session_state
page_header("Inventory Management", "Raw-material stock, reservations and consumption linked to production orders. Material master, BOM rates and opening stock are SIMULATED demonstration data.")
plan = ensure_plan(); mv = materials_view(plan)
stock, lines, summ = mv["stock"], mv["req_lines"], mv["summary"].set_index("material_id")
if ss.get("inv_msg"): getattr(st, ss.inv_msg[0])(ss.inv_msg[1]); ss.inv_msg = None
st.markdown(badge("SIMULATED material data - not factory data", "warn") + " &nbsp; " + f"Simulated records: {reg.status()['simulated']} ({reg.status()['simulated_pct']:.1f}% of operational records, cap 15%)", unsafe_allow_html=True)

n_short = int((summ.status == "Shortage").sum())
kpi_row([("Tracked inventory items", len(stock)), ("Available inventory (kg)", f"{stock.available.sum():,.0f}"),
         ("Items below reorder level", int((stock.available < stock.reorder_level).sum())), ("Material shortage alerts", n_short, "Materials that cannot cover scheduled demand")])

tbl = stock.assign(shortage=stock.material_id.map(summ.status))
show = tbl[["material_id", "description", "used_in", "on_hand", "reserved", "available", "safety_stock", "reorder_level", "status", "data_source"]].copy()
show.columns = ["Material", "Description", "Used in process", "Current stock (kg)", "Reserved (kg)", "Available (kg)", "Safety stock", "Reorder level", "Status", "Data source"]
st.dataframe(show.round(0), hide_index=True, use_container_width=True)
st.caption("Status: Out of Stock = nothing on hand; Critical = available below safety stock; Low Stock = available below reorder level; otherwise Healthy.")

L = dict(height=320, margin=dict(l=0, r=0, t=40, b=0), plot_bgcolor="#FFFFFF")
SC = {"Healthy": "#269B70", "Low Stock": "#E9A23B", "Critical": "#D9534F", "Out of Stock": "#748094"}
a, b = st.columns(2)
a.plotly_chart(px.bar(stock, x="material_id", y="on_hand", color="status", color_discrete_map=SC, title="Stock quantity by material (kg)").update_layout(xaxis_title=None, yaxis_title=None, **L), use_container_width=True)
b.plotly_chart(px.pie(stock.groupby("status").size().reset_index(name="n"), names="status", values="n", hole=.5, color="status", color_discrete_map=SC, title="Stock status distribution").update_layout(**L), use_container_width=True)
c, d = st.columns(2)
av = stock.melt(id_vars="material_id", value_vars=["available", "reserved"], var_name="part", value_name="kg")
c.plotly_chart(px.bar(av, x="material_id", y="kg", color="part", barmode="stack", title="Inventory availability (available vs reserved)", color_discrete_map={"available": "#1769AA", "reserved": "#748094"}).update_layout(xaxis_title=None, yaxis_title=None, **L), use_container_width=True)
fig = go.Figure(); fig.add_bar(x=stock.material_id, y=stock.available, name="Available", marker_color="#1769AA")
fig.add_scatter(x=stock.material_id, y=stock.reorder_level, mode="markers", name="Reorder level", marker=dict(symbol="line-ew", size=22, line=dict(width=3, color="#E9A23B")))
fig.add_scatter(x=stock.material_id, y=stock.safety_stock, mode="markers", name="Safety stock", marker=dict(symbol="line-ew", size=22, line=dict(width=3, color="#D9534F")))
d.plotly_chart(fig.update_layout(title="Inventory against reorder level and safety stock (kg)", **L), use_container_width=True)

# ---- shortage detection linked to orders
st.subheader("Material shortage detection")
bad = mv["lines"][mv["lines"].state != "Covered"]
if bad.empty: st.success("Every scheduled requirement is covered by stock and expected receipts.")
else:
    sh = bad.groupby(["order_id", "material_id"]).agg(deficit_kg=("short_qty", "sum"), first_needed=("need_ts", "min"), state=("state", "first")).reset_index().sort_values(["first_needed", "order_id"])
    st.error(f"{bad.order_id.nunique()} production order(s) are flagged for material shortage across {bad.material_id.nunique()} material(s).")
    st.dataframe(sh.round({"deficit_kg": 0}).rename(columns={"order_id": "Order", "material_id": "Material", "deficit_kg": "Deficit (kg)", "first_needed": "First needed", "state": "Cause"}), hide_index=True, use_container_width=True, height=260)

# ---- actions
st.subheader("Stock actions")
t1, t2, t3, t4, t5 = st.tabs(["Stock count / adjustment", "Receipt", "Reserve, release, issue for an order", "Safety stock and reorder level", "Add item"])
mats = list(stock.material_id)
with t1:
    m = st.selectbox("Material", mats, key="adj_m"); cur = float(stock.set_index("material_id").loc[m, "on_hand"])
    new = st.number_input("Counted stock (kg)", 0.0, 1e9, cur, 1000.0, key=f"adj_v_{m}_{cur:.0f}"); why = st.text_input("Reason", "", key="adj_r")
    if st.button("Post adjustment"):
        try:
            dlt = inv.record_adjustment(m, new, why); db.log_activity("Inventory Management", "Inventory adjusted", f"{m}: {dlt:+,.0f} kg ({why})")
            ss.inv_msg = ("success", f"Adjustment posted ({dlt:+,.0f} kg). MRP and readiness were recalculated."); st.rerun()
        except ValueError as e: st.error(str(e))
with t2:
    m2 = st.selectbox("Material", mats, key="rc_m"); q = st.number_input("Received quantity (kg)", 0.0, 1e9, 0.0, 1000.0, key="rc_q"); ref = st.text_input("Reference", "manual receipt", key="rc_ref")
    st.caption("Receipts against a purchase order are recorded on the MRP & Procurement page so the order status stays in step.")
    if st.button("Post receipt"):
        try:
            inv.record_receipt(m2, q, ref); db.log_activity("Inventory Management", "Stock receipt", f"{m2}: +{q:,.0f} kg"); ss.inv_msg = ("success", "Receipt posted."); st.rerun()
        except ValueError as e: st.error(str(e))
with t3:
    orders = plan["tables"]["orders_all"]; orders = orders[orders.status_manual != "Completed"]
    o = st.selectbox("Order", orders.order_id.tolist(), index=len(orders) - 1, key="rs_o")
    ol = lines[lines.order_id == o].groupby("material_id").agg(req=("qty_gross", "sum"), remaining=("qty_remaining", "sum"), reserved=("qty_reserved", "sum")).reset_index()
    ol["available"] = ol.material_id.map(stock.set_index("material_id").available)
    st.dataframe(ol.round(0).rename(columns={"material_id": "Material", "req": "Required (kg)", "remaining": "Still to consume", "reserved": "Reserved for order", "available": "Available now"}), hide_index=True, use_container_width=True)
    r1, r2, r3 = st.columns(3)
    if r1.button("Reserve available material for this order"):
        done = []
        for r in ol.itertuples():
            q = min(r.remaining - r.reserved, max(r.available, 0))
            if q > 1e-6: inv.reserve(int(o), r.material_id, q); done.append(r.material_id)
        db.log_activity("Inventory Management", "Material reserved", f"order {o}: {', '.join(done) or 'nothing available'}")
        ss.inv_msg = ("success" if done else "warning", f"Reserved {', '.join(done)}." if done else "Nothing is available to reserve."); st.rerun()
    if r2.button("Release this order's reservations"):
        for r in ol.itertuples():
            if r.reserved > 1e-6: inv.release(int(o), r.material_id, r.reserved)
        db.log_activity("Inventory Management", "Reservation released", f"order {o}"); ss.inv_msg = ("info", "Reservations released."); st.rerun()
    if r3.button("Issue reserved material (consume)"):
        try:
            for r in ol.itertuples():
                if r.reserved > 1e-6: inv.issue(int(o), r.material_id, r.reserved)
            db.log_activity("Inventory Management", "Material issued", f"order {o}"); ss.inv_msg = ("success", "Reserved material issued to the order; stock and requirements updated."); st.rerun()
        except ValueError as e: st.error(str(e))
with t4:
    m4 = st.selectbox("Material", mats, key="lv_m"); r4 = stock.set_index("material_id").loc[m4]
    l1, l2 = st.columns(2)
    ss_ = l1.number_input("Safety stock (kg)", 0.0, 1e9, float(r4.safety_stock), 1000.0, key=f"lv_s_{m4}"); ro = l2.number_input("Reorder level (kg)", 0.0, 1e9, float(r4.reorder_level), 1000.0, key=f"lv_r_{m4}")
    if st.button("Save levels"):
        if ro < ss_: st.error("Reorder level cannot be below safety stock.")
        else:
            reg.guarded_update("sim_materials", m4, {"safety_stock": ss_, "reorder_level": ro}); db.log_activity("Inventory Management", "Reorder level adjusted", m4)
            ss.inv_msg = ("success", "Levels saved (record stays SIMULATED; change is in the audit log)."); st.rerun()
with t5:
    st.caption(f"A new item is a simulated record and counts toward the cap. Room for {reg.status()['headroom']} more simulated record(s).")
    i1, i2, i3 = st.columns(3)
    nid = i1.text_input("Material ID", "RM-NEW"); nd = i2.text_input("Description", "New material (simulated)"); nq = i3.number_input("Opening stock (kg)", 0.0, 1e9, 1000.0)
    j1, j2 = st.columns(2); ns = j1.number_input("Safety stock", 0.0, 1e9, 100.0); nr = j2.number_input("Reorder level", 0.0, 1e9, 300.0)
    if st.button("Add inventory item"):
        try:
            if nr < ns: raise ValueError("Reorder level cannot be below safety stock.")
            reg.guarded_insert("sim_materials", [dict(material_id=nid.strip(), description=nd, unit="kg", opening_stock=nq, safety_stock=ns, reorder_level=nr)], detail="user-added item")
            db.log_activity("Inventory Management", "Item added (simulated)", nid); ss.inv_msg = ("success", f"{nid} added as a SIMULATED record."); st.rerun()
        except reg.SimulationCapExceeded as e: st.error(str(e))
        except (ValueError, Exception) as e: st.error(f"Item not added: {e}")

st.subheader("BOM consumption assumptions (simulated)")
st.dataframe(mv["bom"].rename(columns={"bom_id": "BOM", "process_code": "Process", "material_id": "Material", "basis": "Basis", "rate_kg": "kg per m2 (per colour if stated)"}).drop(columns="created"), hide_index=True, use_container_width=True)
st.caption("Area = running metres x film width (mm / 1000). The width unit is an unverified assumption. Rates are illustrative, not measured.")
st.subheader("Stock transactions")
tx = mv["transactions"]
st.dataframe(tx.sort_values("id", ascending=False).head(50) if len(tx) else pd.DataFrame(columns=["ts", "material_id", "kind", "qty_delta", "ref", "note"]), hide_index=True, use_container_width=True, height=220)
st.download_button("Download inventory CSV", to_csv_bytes(show), "inventory.csv", "text/csv")
