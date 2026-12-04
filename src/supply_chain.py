"""Simplified supply-chain view: suppliers -> material inventory -> manufacturing -> finished product -> delivery.
Everything is read from the shared plan, inventory/MRP results and delivery table; nothing is stored here."""
import pandas as pd
import plotly.graph_objects as go


def balance(orders_all, delivery, mv, plan):
    open_o = orders_all[orders_all.status_manual != "Completed"]
    d = delivery.set_index("order_id")
    ok = d.status.isin(["On Track", "Completed"])
    S = mv["summary"]
    sched_complete = set(plan["metrics"]["order_completion"].query("complete").order_id)
    return {
        "tracked_products": int(open_o.product_id.nunique()),
        "production_demand_m": float(open_o.running_meter.sum()),
        "planned_production_m": float(open_o[open_o.order_id.isin(sched_complete)].running_meter.sum()),
        "unfulfilled_m": float(open_o[open_o.order_id.map(lambda i: not ok.get(i, False))].running_meter.sum()),
        "fulfilment_pct": float(ok.reindex(open_o.order_id).mean() * 100) if len(open_o) else float("nan"),
        "materials_total": len(S), "materials_ok": int((S.status == "OK").sum()),
        "material_availability_pct": float((S.status == "OK").mean() * 100) if len(S) else float("nan"),
        "procurement_materials": int((S.planned_qty > 0).sum()), "procurement_kg": float(S.planned_qty.sum()),
        "open_pos": int(mv["pos"].status.isin(["Planned", "Created", "In Transit"]).sum()) if len(mv["pos"]) else 0,
    }


def alerts(delivery, mv, plan):
    out = []
    for sev, text in mv["alerts"]:
        kind = "Procurement delay" if text.startswith(("Delayed supply", "Purchase order")) else "Insufficient material"
        out.append((sev, f"{kind}: {text}", "app_pages/07_MRP_Procurement.py"))
    cap = plan["metrics"]["capacity"]
    for r in cap[cap.status == "OVERLOADED"].itertuples():
        out.append(("warning", f"Capacity shortage: {r.machine_code} is loaded to {r.load_ratio:.2f}x its available time.", "app_pages/05_Resource_Management.py"))
    n_risk, n_del = int((delivery.status == "At Risk").sum()), int((delivery.status == "Delayed").sum())
    if n_risk: out.append(("warning", f"Production orders at risk: {n_risk}.", "app_pages/09_Delivery_Management.py"))
    if n_del: out.append(("error", f"Potential fulfilment delays: {n_del} order(s) planned after their due date.", "app_pages/09_Delivery_Management.py"))
    return out


def flow_figure(b, delivery, mv, plan):
    S = mv["summary"]; short = int((S.status == "Shortage").sum()); cnt = delivery.status.value_counts()
    cap = plan["metrics"]["capacity"]
    nodes = [("Suppliers (simulated)", f"{len(mv['offers'])} offers<br>{b['open_pos']} open POs", "#748094" if b["open_pos"] == 0 else "#1769AA"),
             ("Material inventory", f"{b['materials_ok']}/{b['materials_total']} materials OK<br>{short} in shortage", "#D9534F" if short else "#269B70"),
             ("Manufacturing", f"{len(plan['schedule'])} operations<br>{int((cap.status == 'OVERLOADED').sum())} machines overloaded", "#E9A23B" if (cap.status == "OVERLOADED").any() else "#269B70"),
             ("Finished product", f"{b['planned_production_m'] / 1e6:.1f} M m planned<br>of {b['production_demand_m'] / 1e6:.1f} M m demand", "#1769AA"),
             ("Customer / delivery", f"{cnt.get('On Track', 0)} on track, {cnt.get('At Risk', 0)} at risk<br>{cnt.get('Delayed', 0)} delayed", "#D9534F" if cnt.get("Delayed", 0) else "#269B70")]
    fig = go.Figure(); w, gap = 1.6, 0.5
    for i, (t, sub, col) in enumerate(nodes):
        x0 = i * (w + gap)
        fig.add_shape(type="rect", x0=x0, x1=x0 + w, y0=0, y1=1, line=dict(color=col, width=2), fillcolor="#FFFFFF")
        fig.add_annotation(x=x0 + w / 2, y=0.68, text=f"<b>{t}</b>", showarrow=False, font=dict(size=12, color="#17324D"))
        fig.add_annotation(x=x0 + w / 2, y=0.33, text=sub, showarrow=False, font=dict(size=11, color=col))
        if i < len(nodes) - 1:
            fig.add_annotation(x=x0 + w + gap - 0.03, y=0.5, ax=x0 + w + 0.03, ay=0.5, xref="x", yref="y", axref="x", ayref="y", showarrow=True, arrowhead=3, arrowwidth=2, arrowcolor="#748094", text="")
    fig.update_xaxes(visible=False, range=[-0.1, len(nodes) * (w + gap) - gap + 0.1]); fig.update_yaxes(visible=False, range=[-0.1, 1.1])
    return fig.update_layout(height=190, margin=dict(l=0, r=0, t=5, b=0), plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
