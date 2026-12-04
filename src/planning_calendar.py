"""Operating-time axis. Scheduling runs on OPERATING MINUTES (minutes the plant is open) counted from plan start;
this module converts to and from calendar timestamps. Operations may pause outside operating hours and resume.
Operating weekdays: the first N days of the week, Monday first (5 = Mon-Fri)."""
import numpy as np
import pandas as pd

NS = 60e9


class PlanningCalendar:
    def __init__(self, plan_start, hours_per_day=24.0, days_per_week=7, day_start_hour=0.0, max_days=4000):
        if not (0 < hours_per_day <= 24) or not (1 <= days_per_week <= 7) or day_start_hour < 0 \
                or day_start_hour + hours_per_day > 24:
            raise ValueError("Invalid planning calendar")
        self.plan_start = pd.Timestamp(plan_start)
        self.hours, self.dpw, self.start_hour = float(hours_per_day), int(days_per_week), float(day_start_hour)
        self.continuous = self.hours == 24 and self.dpw == 7
        self.day_len = self.hours * 60.0
        if not self.continuous:
            days = pd.date_range(self.plan_start.normalize(), periods=max_days, freq="D")
            days = days[days.weekday < self.dpw]
            self._ws = (days + pd.to_timedelta(self.start_hour, unit="h")).values.astype("datetime64[ns]").astype("int64")
            self._we = self._ws + int(self.day_len * NS)
            self._cs = np.arange(len(days)) * self.day_len          # cumulative operating minutes at window start
            self._ce = self._cs + self.day_len
            self._days = days
            self._base = self._abs(self.plan_start)

    # calendar -> cumulative operating minutes since the first window
    def _abs(self, ts):
        t = pd.Timestamp(ts).value
        i = int(np.searchsorted(self._we, t, side="right"))
        if i >= len(self._ws): return float(self._ce[-1])
        return float(self._cs[i]) if t <= self._ws[i] else float(self._cs[i] + (t - self._ws[i]) / NS)

    def to_op(self, ts):
        """Operating minutes between plan start and ts (non-operating time contributes nothing)."""
        if self.continuous: return (pd.Timestamp(ts) - self.plan_start).total_seconds() / 60.0
        return self._abs(ts) - self._base

    def to_cal(self, op_min, side="start"):
        """Calendar timestamp of an operating-minute offset. side='start' resolves a window-boundary to the
        next window opening; side='end' resolves it to the closing of the window where work finished."""
        if self.continuous: return self.plan_start + pd.Timedelta(minutes=float(op_min))
        a = float(op_min) + self._base
        i = int(np.searchsorted(self._ce, a, side="right" if side == "start" else "left"))
        i = min(i, len(self._ws) - 1)
        return pd.Timestamp(int(self._ws[i] + (a - self._cs[i]) * NS))

    def operating_days_in(self, horizon_days):
        """Number of operating days among the first horizon_days calendar days from plan start."""
        d0 = self.plan_start.normalize()
        idx = pd.date_range(d0, periods=int(horizon_days), freq="D")
        return int((idx.weekday < self.dpw).sum())

    def nominal_available_minutes(self, horizon_days):
        """Available minutes = operating hours/day x 60 x planning days (planning days = operating days in horizon)."""
        return self.hours * 60.0 * self.operating_days_in(horizon_days)

    def horizon_op_minutes(self, horizon_days):
        return self.to_op(self.plan_start.normalize() + pd.Timedelta(days=int(horizon_days)))


def merge_intervals(intervals):
    """Merge overlapping or touching (start, end) intervals so downtime is never double counted."""
    out = []
    for s, e in sorted((float(a), float(b)) for a, b in intervals if b > a):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [tuple(x) for x in out]


def downtime_to_op_intervals(events, calendar):
    """events: DataFrame[machine_code, start, end] in calendar time -> {machine: merged operating-minute intervals}.
    Downtime that falls entirely outside operating hours removes no operating time."""
    res = {}
    if events is None or len(events) == 0:
        return res
    for r in events.itertuples():
        s, e = calendar.to_op(r.start), calendar.to_op(r.end)
        res.setdefault(r.machine_code, []).append((max(s, 0.0), e))
    return {m: merge_intervals(v) for m, v in res.items()}


def clipped_minutes(intervals, lo, hi):
    return sum(max(min(e, hi) - max(s, lo), 0.0) for s, e in merge_intervals(intervals))
