"""Display-only conversions. Internal values stay in minutes."""
def to_hours(minutes): return minutes / 60.0
def to_days(minutes, hours_per_day=24.0): return minutes / (60.0 * hours_per_day)
def fmt_duration(minutes):
    if minutes != minutes: return "n/a"
    m = abs(minutes); sign = "-" if minutes < 0 else ""
    if m >= 2880: return f"{sign}{m/1440:.1f} d"
    if m >= 120: return f"{sign}{m/60:.1f} h"
    return f"{sign}{m:.0f} min"
