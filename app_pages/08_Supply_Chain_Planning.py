import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import plotly.express as px
import streamlit as st
from src.state import init_state, ensure_plan, materials_view
from src.ui_components import inject_css, page_header, kpi_row, badge
from src.delivery import delivery_table
from src import supply_chain as sc

init_state(); inject_css(); ss = st.session_state
page_header("Supply Chain Planning (SCP)", "Connects procurement, inventory, manufacturing and order fulfilment. Everything here is read from the other modules, so changes there appear here.")
plan = ensure_plan(); mv = materials_view(plan)
D = delivery_table(plan["tables"]["orders_all"], plan["metrics"]["order_completion"], mv["readiness"])
B = sc.balance(plan["tables"]["orders_all"], D, mv, plan)
st.plotly_chart(sc.flow_figure(B, D, mv, plan), use_container_width=True)
st.markdown(badge("Supplier, stock and BOM data are SIMULATED", "warn"), unsafe_allow_html=True)
kpi_row([("Tracked products", B["tracked_products"]), ("Material availability", f"{B['material_availability_pct']:.0f}%", f"{B['materials_ok']} of {B['materials_total']} materials fully covered"),
         ("Production order fulfilment", f"{B['fulfilment_pct']:.0f}%", "Open orders On Track or Completed"), ("Procurement requirements", f"{B['procurement_materials']} materials", f"{B['procurement_kg']:,.0f} kg suggested")])

st.subheader("Supply-demand balance")
bal = pd.DataFrame({"Measure": ["Production demand", "Planned production (fully scheduled orders)", "Unfulfilled demand (orders not on track)"],
                    "Running metres": [B["production_demand_m"], B["planned_production_m"], B["unfulfilled_m"]]})
x1, x2 = st.columns(2)
x1.dataframe(bal.round(0), hide_index=True, use_container_width=True)
S = mv["summary"]
x2.plotly_chart(px.bar(S.melt(id_vars="material_id", value_vars=["gross_requirement", "available", "scheduled_receipts"], var_name="m", value_name="kg"), x="material_id", y="kg", color="m", barmode="group", title="Material demand vs availability (kg)",
                       color_discrete_map={"gross_requirement": "#1769AA", "available": "#269B70", "scheduled_receipts": "#E9A23B"})
                .update_layout(height=280, margin=dict(l=0, r=0, t=40, b=0), xaxis_title=None, yaxis_title=None, legend_title=None, plot_bgcolor="#FFFFFF"), use_container_width=True)

st.subheader("Supply chain alerts")
al = sc.alerts(D, mv, plan)
if not al: st.success("No supply chain alerts.")
for sev, text, target in al[:14]:
    a, b = st.columns([6, 1]); getattr(a, sev)(text); b.page_link(target, label="Open")

st.subheader("Suppliers (simulated)")
o = mv["offers"].drop(columns="created").rename(columns={"offer_id": "Offer", "supplier_id": "Supplier ID", "supplier_name": "Supplier", "material_id": "Material", "lead_time_days": "Lead time (d)", "lot_size": "Lot (kg)", "capacity_per_month": "Capacity (kg/month)", "data_source": "Data source"})
st.dataframe(o, hide_index=True, use_container_width=True)
st.caption("No supplier performance ratings are shown: the data has no performance history. No transport network is modelled.")
