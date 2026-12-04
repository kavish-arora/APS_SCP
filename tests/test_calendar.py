import pandas as pd, pytest
from dataclasses import replace
from src.data_loader import load_raw
from src.settings import PlanningSettings, SPEED_UNITS, ASSUMPTIONS
from src.planning_calendar import PlanningCalendar, merge_intervals, downtime_to_op_intervals
from src.planning import run_plan
from src.schedule_validation import validate_schedule

RAW = load_raw()
S = PlanningSettings(priority_convention="HIGHER_IS_MORE_URGENT")
PS = pd.Timestamp("2022-09-11")   # a Sunday

def test_continuous_default_and_nominal_formula():
    c = PlanningCalendar(PS)
    assert c.continuous and c.nominal_available_minutes(61) == 24 * 60 * 61
    assert c.to_op(PS + pd.Timedelta(hours=5)) == 300 and c.to_cal(300) == PS + pd.Timedelta(hours=5)

def test_nominal_formula_with_custom_calendar():
    c = PlanningCalendar(pd.Timestamp("2022-09-12"), 8, 5)            # Monday start, 8 h x 5 days
    assert c.operating_days_in(14) == 10 and c.nominal_available_minutes(14) == 8 * 60 * 10
    assert c.horizon_op_minutes(14) == c.nominal_available_minutes(14)

def test_calendar_roundtrip_and_gaps():
    c = PlanningCalendar(pd.Timestamp("2022-09-12"), 8, 5)
    assert c.to_op(pd.Timestamp("2022-09-12 20:00")) == 480                       # after window: only 8 h counted
    assert c.to_op(pd.Timestamp("2022-09-17")) == c.to_op(pd.Timestamp("2022-09-19"))   # weekend adds nothing
    assert c.to_cal(480 + 60, "start") == pd.Timestamp("2022-09-13 01:00")
    assert c.to_cal(480, "end") == pd.Timestamp("2022-09-12 08:00")
    assert c.to_cal(480, "start") == pd.Timestamp("2022-09-13 00:00")

def test_downtime_merged_without_double_counting():
    assert merge_intervals([(0, 100), (50, 150), (150, 200), (300, 310)]) == [(0, 200), (300, 310)]
    c = PlanningCalendar(PS)
    ev = pd.DataFrame({"machine_code": ["M3", "M3"], "start": [PS, PS + pd.Timedelta(hours=1)],
                       "end": [PS + pd.Timedelta(hours=2), PS + pd.Timedelta(hours=3)]})
    assert downtime_to_op_intervals(ev, c)["M3"] == [(0.0, 180.0)]

def test_downtime_outside_operating_hours_removes_nothing():
    c = PlanningCalendar(pd.Timestamp("2022-09-12"), 8, 5)
    ev = pd.DataFrame({"machine_code": ["M1"], "start": [pd.Timestamp("2022-09-12 10:00")], "end": [pd.Timestamp("2022-09-12 20:00")]})
    assert downtime_to_op_intervals(ev, c)["M1"] == []

def test_capacity_subtracts_merged_downtime_and_flags_unavailable():
    ev = pd.DataFrame({"machine_code": ["M3", "M3"], "start": [PS, PS + pd.Timedelta(hours=1)],
                       "end": [PS + pd.Timedelta(hours=2), PS + pd.Timedelta(hours=3)]})
    r = run_plan(RAW, S, "FCFS", downtime_events=ev, unavailable={"M15"})
    cap = r["metrics"]["capacity"].set_index("machine_code")
    nominal = 61 * 1440
    assert cap.loc["M3", "downtime_min"] == 180 and cap.loc["M3", "net_available_min"] == nominal - 180
    assert cap.loc["M15", "status"] == "UNAVAILABLE" and cap.loc["M15", "net_available_min"] == 0
    assert validate_schedule(r["schedule"], r["ops"], r["orders"], r["calendar"], r["unavailable"], r["downtime_op"]) == []

def test_changing_calendar_recalculates_everything():
    base = run_plan(RAW, S, "EDD")
    short = run_plan(RAW, replace(S, operating_hours_per_day=8, operating_days_per_week=5), "EDD")
    b, s = base["metrics"], short["metrics"]
    assert base["fingerprint"] != short["fingerprint"]
    assert s["makespan_calendar_min"] > b["makespan_calendar_min"]
    assert s["total_tardiness_min"] > b["total_tardiness_min"]
    cb, cs = b["capacity"].set_index("machine_code"), s["capacity"].set_index("machine_code")
    assert cs.loc["M3", "nominal_available_min"] < cb.loc["M3", "nominal_available_min"]
    assert cs.loc["M3", "load_ratio"] > cb.loc["M3", "load_ratio"] and s["bottleneck_machine"] == "M3"
    assert "not an actual factory operating schedule" in base["calendar_label"]
    assert validate_schedule(short["schedule"], short["ops"], short["orders"], short["calendar"]) == []

def test_speed_unit_is_a_setting_and_raw_values_preserved():
    a = run_plan(RAW, S, "FCFS")["ops"]; b = run_plan(RAW, replace(S, speed_unit="custom", speed_custom_factor=2.0), "FCFS")["ops"]
    assert abs(a.run_minutes.sum() / b.run_minutes.sum() - 2.0) < 1e-9
    assert RAW["machine"].MinSpeed.tolist()[:3] == [200, 200, 200]
    assert ASSUMPTIONS["speed_unit"]["status"] == "UNVERIFIED_ASSUMPTION" and "m_per_hour" in SPEED_UNITS
    assert ASSUMPTIONS["setup_time_unit"]["value"] == "minutes"

def test_settings_validation():
    for bad in (dict(operating_hours_per_day=0), dict(operating_days_per_week=8), dict(day_start_hour=20, operating_hours_per_day=8)):
        with pytest.raises(ValueError): replace(S, **bad).validate()
