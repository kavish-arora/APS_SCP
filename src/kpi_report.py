"""KPI Analytics tables. Utilisation is NOT called OEE: OEE needs availability, performance and quality data the dataset lacks.
No historical series exists in the dataset, so trends are not produced; every figure describes the current plan."""
import numpy as np
import pandas as pd


def production_kpis(orders_all, plan, process_names):
    s = plan["schedule"]; oc = plan["metrics"]["order_completion"]
    open_o = orders_all[orders_all.status_manual != "Completed"]
    k = {"Total production orders": len(orders_all), "Total production quantity (m)": float(orders_all.running_meter.sum()),
         "Completed orders (marked)": int((orders_all.status_manual == "Completed").sum()), "Pending orders (not fully scheduled)": int((~oc.complete).sum() + (~orders_all.include_in_schedule).sum()),
         "Scheduled production workload (h)": float(s.duration_min.sum() / 60)}
    wl = s.assign(Process=s.process_code.map(process_names)).groupby("Process").duration_min.sum().div(60).rename("Workload (h)").reset_index()
    return k, wl


def machine_table(plan, names):
    c = plan["metrics"]["capacity"].copy()
    return pd.DataFrame({"Machine": c.machine_code, "Name": c.machine_code.map(names), "Available (h)": c.net_available_min / 60, "Busy (h)": c.busy_min_total / 60,
                         "Idle in horizon (h)": c.idle_min_in_horizon / 60, "Utilisation": c.utilisation_schedule_window, "Load ratio": c.load_ratio, "Status": c.status})


def scheduling_kpis(plan, orders_all):
    m = plan["metrics"]; oc = m["order_completion"].copy()
    rel = orders_all.set_index("order_id").release_date
    done = oc[oc.complete]
    flow = ((pd.to_datetime(done.completion_time) - done.order_id.map(rel)).dt.total_seconds() / 86400)
    return {"Makespan (days)": m["makespan_calendar_min"] / 1440, "Average flow time (days)": float(flow.mean()) if len(flow) else float("nan"),
            "Total tardiness (days)": m["total_tardiness_min"] / 1440, "Tardy orders": m["tardy_orders"],
            "Workload imbalance (std, h)": m["workload_imbalance_std_min"] / 60, "Average schedule utilisation": m["avg_utilisation"],
            "Operations unscheduled": m["unscheduled_ops"]}


def inventory_kpis(mv):
    s, S = mv["stock"], mv["summary"]
    return {"Total stock (kg)": float(s.on_hand.sum()), "Available stock (kg)": float(s.available.sum()), "Reserved stock (kg)": float(s.reserved.sum()),
            "Items below reorder level": int((s.available < s.reorder_level).sum()), "Net material shortage (kg)": float(S.net_requirement.sum())}


def delivery_kpis(delivery):
    c = delivery.status.value_counts()
    return {"On Track": int(c.get("On Track", 0)), "At Risk": int(c.get("At Risk", 0)), "Delayed": int(c.get("Delayed", 0)), "Completed": int(c.get("Completed", 0)),
            "Total expected delay (days)": float(delivery.expected_delay_min.sum(skipna=True) / 1440)}


def as_frame(d, name="Value"):
    return pd.DataFrame({"KPI": list(d), name: list(d.values())})
