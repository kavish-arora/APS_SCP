"""Prints the colour-capacity report and the ON/OFF comparison for each rule. Run: python tools/constraint_report.py"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from src.data_loader import load_raw
from src.settings import PlanningSettings
from src.constraint_analysis import capacity_report, compare_on_off

raw = load_raw()
s = PlanningSettings(priority_convention="HIGHER_IS_MORE_URGENT")   # for exercising PRIORITY only; not an established convention
for days in (61, 64):
    r = capacity_report(raw, PlanningSettings(horizon_days=days, priority_convention=s.priority_convention))
    f = r["forced"]["M3"]
    print(f"{days} d | {r['calendar_label']}\n  M3-only orders {f['n_orders']}, run {f['run_min']/60:.0f} h, setup {f['setup_min']/60:.0f} h, "
          f"available {r['available_min_per_machine']/60:.0f} h, deficit {f['deficit_run_min']/60:.0f} h (incl. setup {f['deficit_incl_setup_min']/60:.0f} h)")
for rule in ["FCFS", "SPT", "EDD", "PRIORITY"]:
    c = compare_on_off(raw, s, rule)
    for k, v in c.items():
        m = v["metrics"]
        print(f"{rule:8s} {k:3s} makespan {m['makespan_calendar_min']/1440:6.1f} d  tardiness {m['total_tardiness_min']/1440:6.0f} d  "
              f"tardy {m['tardy_orders']:2d}  beyond-horizon ops {m['ops_beyond_horizon']:3d}  bottleneck {m['bottleneck_machine']}")
