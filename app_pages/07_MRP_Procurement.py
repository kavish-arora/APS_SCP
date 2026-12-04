import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import plotly.express as px
import streamlit as st
from src import database as db, procurement as proc
from src.state import init_state, ensure_plan, materials_view
from src.ui_components import inject_css, page_header, kpi_row, badge
from src.exports import to_csv_bytes

init_state(); inject_css(); ss = st.session_state
page_header("MRP & Procurement", "Time-phased material requirements from the live schedule, planned purchase orders, expected receipts and supply alerts.")
plan = ensure_plan()
ss.mrp_safety = st.sidebar.checkbox("Protect safety stock in MRP", ss.get("mrp_safety", True))
mv = materials_view(plan); S = mv["summary"]; pos = mv["pos"]
if ss.get("mrp_msg"): getattr(st, ss.mrp_msg[0])(ss.mrp_msg[1]); ss.mrp_msg = None
st.markdown(badge("Supplier, lead-time and BOM data are SIMULATED", "warn") + f" &nbsp; MRP as-of {mv['as_of']:%d %b %Y} (planning start). Need dates come from the schedule; unscheduled orders use their release date.", unsafe_allow_html=True)

open_po = pos[pos.status.isin(["Planned", "Created", "In Transit"])]
kpi_row([("Material requirement lines", len(mv["req_lines"]), f"{S.gross_requirement.gt(0).sum()} materials in demand"), ("Material shortages", int((S.status == "Shortage").sum())),
         ("Purchase recommendations", int((S.planned_qty > 0).sum())), ("Pending purchase orders", len(open_po), "Planned, Created or In Transit")])

for sev, text in mv["alerts"]: getattr(st, sev)(text)
if not mv["alerts"]: st.success("No material or supply alerts.")

st.subheader("Material requirements and procurement recommendations")
t = S.assign(usable=S.on_hand - S.reserved - (S.safety_stock if ss.mrp_safety else 0))
show = t[["material_id", "gross_requirement", "reserved_cover", "on_hand", "reserved", "safety_stock", "usable", "scheduled_receipts", "net_requirement", "first_shortage", "planned_qty", "supplier", "lead_time_days", "planned_order_date", "planned_arrival", "days_late", "status"]].copy()
show.columns = ["Material", "Gross requirement", "Covered by reservation", "On hand", "Reserved", "Safety stock", "Usable stock", "Scheduled receipts", "Net requirement", "First shortage", "Suggested PO qty", "Supplier (simulated)", "Lead time (d)", "Order by", "Expected arrival", "Days late", "Status"]
for c in ("First shortage", "Order by", "Expected arrival"): show[c] = pd.to_datetime(show[c]).dt.strftime("%d %b %Y").fillna("")
st.dataframe(show.round(0), hide_index=True, use_container_width=True)
st.caption("Gross = remaining requirement of all open orders. Net = gross - reservations - usable stock (on hand - reserved - safety stock) - scheduled receipts. The suggested quantity covers the time-phased peak deficit, rounded up to the supplier's lot size.")
g1, g2 = st.columns([1, 3])
if g1.button("Generate planned purchase orders", type="primary"):
    n = proc.persist_planned(mv["planned"], mv["as_of"]); db.log_activity("MRP & Procurement", "Purchase recommendation generated", f"{n} planned order(s)")
    ss.mrp_msg = ("success", f"{n} planned purchase order(s) generated from the current MRP run (derived records with lineage)."); st.rerun()
fig = px.bar(S.melt(id_vars="material_id", value_vars=["gross_requirement", "on_hand", "net_requirement"], var_name="m", value_name="kg"), x="material_id", y="kg", color="m", barmode="group", title="Requirement vs stock (kg)",
             color_discrete_map={"gross_requirement": "#1769AA", "on_hand": "#269B70", "net_requirement": "#D9534F"})
st.plotly_chart(fig.update_layout(height=320, margin=dict(l=0, r=0, t=40, b=0), xaxis_title=None, yaxis_title=None, legend_title=None, plot_bgcolor="#FFFFFF"), use_container_width=True)

st.subheader("Purchase orders")
if pos.empty: st.info("No purchase orders yet. Generate planned purchase orders above.")
else:
    pv = pos[["po_id", "material_id", "supplier_id", "qty", "order_date", "expected_date", "status", "origin", "data_source", "received_qty", "received_date", "edited"]].copy()
    st.dataframe(pv.sort_values("po_id"), hide_index=True, use_container_width=True, height=240)
    sel = st.selectbox("Purchase order", pos.po_id.tolist(), key="po_sel"); po = pos.set_index("po_id").loc[sel]
    st.caption(f"PO {sel}: {po.material_id}, {po.qty:,.0f} kg, status **{po.status}** ({po.data_source}).")
    if po.status in ("Planned", "Created", "In Transit"):
        offers = mv["offers"][mv["offers"].material_id == po.material_id]
        e1, e2, e3 = st.columns(3)
        nq = e1.number_input("Quantity (kg)", 1.0, 1e9, float(po.qty), 1000.0, key=f"po_q_{sel}")
        ofid = e2.selectbox("Supplier offer", offers.offer_id.tolist(), index=max(0, offers.offer_id.tolist().index(po.offer_id)) if po.offer_id in offers.offer_id.tolist() else 0, key=f"po_o_{sel}",
                            format_func=lambda i: f"{offers.set_index('offer_id').loc[i, 'supplier_name']} ({offers.set_index('offer_id').loc[i, 'lead_time_days']:.0f} d, lot {offers.set_index('offer_id').loc[i, 'lot_size']:,.0f})")
        ex = e3.date_input("Expected delivery", pd.Timestamp(po.expected_date).date(), key=f"po_d_{sel}")
        if st.button("Save purchase order changes"):
            try:
                proc.update(sel, qty=nq, offer=offers.set_index("offer_id").loc[ofid].rename_axis("offer_id").reset_index().iloc[0].to_dict() if False else {"offer_id": ofid, "supplier_id": offers.set_index("offer_id").loc[ofid, "supplier_id"]}, expected_date=pd.Timestamp(ex))
                db.log_activity("MRP & Procurement", "Purchase order edited", f"PO {sel}"); ss.mrp_msg = ("success", "Purchase order updated; MRP recalculated."); st.rerun()
            except ValueError as e: st.error(str(e))
    b = st.columns(4); nxt = proc.NEXT[po.status]
    for col, tgt in zip(b, [x for x in nxt if x != "Received"]):
        if col.button(f"Mark {tgt}", key=f"st_{tgt}"):
            try: proc.set_status(sel, tgt); db.log_activity("MRP & Procurement", "Purchase order status changed", f"PO {sel} -> {tgt}"); ss.mrp_msg = ("success", f"PO {sel} is now {tgt}."); st.rerun()
            except ValueError as e: st.error(str(e))
    if "Received" in nxt:
        r1, r2, r3 = st.columns(3)
        rq = r1.number_input("Received quantity (kg)", 1.0, 1e9, float(po.qty), 1000.0, key=f"rq_{sel}"); rd = r2.date_input("Received on", mv["as_of"].date(), key=f"rd_{sel}")
        if r3.button("Record receipt and update inventory", type="primary"):
            try:
                proc.set_status(sel, "Received", received_qty=rq, received_date=pd.Timestamp(rd)); db.log_activity("MRP & Procurement", "Purchase order received", f"PO {sel}: {rq:,.0f} kg")
                ss.mrp_msg = ("success", f"Receipt recorded: inventory increased by {rq:,.0f} kg and availability, shortages and readiness were recalculated."); st.rerun()
            except ValueError as e: st.error(str(e))

with st.expander("Create a purchase order manually"):
    m = st.selectbox("Material", list(S.material_id), key="mp_m"); off = mv["offers"][mv["offers"].material_id == m]
    c1, c2, c3 = st.columns(3)
    mo = c1.selectbox("Supplier offer", off.offer_id.tolist(), key="mp_o", format_func=lambda i: f"{off.set_index('offer_id').loc[i, 'supplier_name']} ({off.set_index('offer_id').loc[i, 'lead_time_days']:.0f} d)")
    mq = c2.number_input("Quantity (kg)", 1.0, 1e9, 10000.0, 1000.0, key="mp_q"); od = c3.date_input("Order date", mv["as_of"].date(), key="mp_d")
    lead = float(off.set_index("offer_id").loc[mo, "lead_time_days"]); ed = st.date_input("Expected delivery", (pd.Timestamp(od) + pd.Timedelta(days=lead)).date(), key=f"mp_e_{mo}_{od}")
    if st.button("Create purchase order"):
        try:
            sid = off.set_index("offer_id").loc[mo, "supplier_id"]; pid = proc.create_manual(m, mo, sid, mq, pd.Timestamp(od), pd.Timestamp(ed))
            db.log_activity("MRP & Procurement", "Purchase order created", f"PO {pid} {m}"); ss.mrp_msg = ("success", f"PO {pid} created."); st.rerun()
        except ValueError as e: st.error(str(e))

st.subheader("Supplier information (simulated)")
st.dataframe(mv["offers"].drop(columns="created").rename(columns={"offer_id": "Offer", "supplier_id": "Supplier", "supplier_name": "Name", "material_id": "Material", "lead_time_days": "Lead time (d)", "lot_size": "Lot size (kg)", "capacity_per_month": "Capacity (kg/month)", "data_source": "Data source"}), hide_index=True, use_container_width=True)
st.caption("No supplier performance ratings are shown: there is no real history to base them on.")
st.subheader("Production readiness by order")
rd = mv["readiness"].drop(columns="deficit_by_material")
st.dataframe(rd.rename(columns={"order_id": "Order", "readiness": "Material readiness", "short_materials": "Short materials"}), hide_index=True, use_container_width=True, height=240)
st.download_button("Download MRP CSV", to_csv_bytes(show), "mrp.csv", "text/csv")
