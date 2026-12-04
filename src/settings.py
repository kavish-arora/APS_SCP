"""Planning settings. Every value that is an assumption carries an explicit status label.
All internal calculations are in MINUTES; hours/days are display conversions only (src/units.py)."""
from dataclasses import dataclass, asdict, field
import hashlib, json
from typing import Optional

# Workbook speed unit is NOT stated anywhere in the files (header, values, comments, properties).
# factor = metres per minute represented by one workbook speed unit.
SPEED_UNITS = {
    "m_per_min": {"label": "metres per minute", "factor": 1.0},
    "m_per_hour": {"label": "metres per hour", "factor": 1.0 / 60.0},
    "custom": {"label": "custom factor (metres per minute per workbook unit)", "factor": None},
}

ASSUMPTIONS = {
    "setup_time_unit": {"value": "minutes", "status": "SUPPORTED_BY_PAPER",
        "note": "Associated research paper defines setup and other scheduling times in minutes."},
    "speed_unit": {"value": "metres per minute", "status": "UNVERIFIED_ASSUMPTION",
        "note": "Not stated in the workbooks or accessible documentation. Original MinSpeed and Ratio Speed values are preserved; the unit is a setting."},
    "planning_calendar": {"value": "continuous 24 h/day, 7 days/week", "status": "MODELLING_ASSUMPTION",
        "note": "The dataset has no shift calendars. This is not an actual factory operating schedule."},
    "printer_colour_capacity": {"value": "printer Color >= product colours", "status": "MODELLING_ASSUMPTION",
        "note": "Meaning of Color is undefined in the dataset and brochure; needs validation with the author or a domain expert."},
    "priority_convention": {"value": "5 Critical, 4 High, 3 Medium, 2 Low, 1 Lowest", "status": "APPLICATION_CONVENTION",
        "note": "The original Prioritas direction is undocumented. The original value is preserved; the application field starts equal to it and uses this frozen scale."},
    "material_data": {"value": "raw materials, BOM, supplier offers and opening stock are simulated demonstration data", "status": "SIMULATED",
        "note": "Tagged SIMULATED, capped at 15% of operational records, never presented as factory data."},
    "film_width_unit": {"value": "millimetres", "status": "UNVERIFIED_ASSUMPTION",
        "note": "The Width workbook gives numbers (1000 to 1210) without a unit; millimetres is assumed for material area calculations."},
}


@dataclass
class PlanningSettings:
    operating_hours_per_day: float = 24.0
    operating_days_per_week: int = 7          # operating days are Monday first: 5 = Mon-Fri
    day_start_hour: float = 0.0               # start of the daily operating window
    horizon_days: int = 61                    # calendar days from plan start
    plan_start: Optional[str] = None          # ISO date; None = earliest order release date
    speed_unit: str = "m_per_min"
    speed_custom_factor: float = 1.0
    include_setup: bool = True
    enforce_colour_limit: bool = True         # UI label: Enforce Printer Colour Capacity
    priority_convention: Optional[str] = "HIGHER_IS_MORE_URGENT"   # frozen application scale (see config.PRIORITY_LEVELS)

    def __post_init__(self):
        self.priority_convention = "HIGHER_IS_MORE_URGENT"

    def validate(self):
        errs = []
        if not (0 < self.operating_hours_per_day <= 24): errs.append("Operating hours/day must be in (0, 24].")
        if not (1 <= int(self.operating_days_per_week) <= 7): errs.append("Operating days/week must be 1 to 7.")
        if self.day_start_hour < 0 or self.day_start_hour + self.operating_hours_per_day > 24:
            errs.append("Operating window must fit inside one day (start hour + hours/day <= 24).")
        if self.horizon_days < 1: errs.append("Planning horizon must be at least 1 day.")
        if self.speed_unit not in SPEED_UNITS: errs.append(f"Unknown speed unit {self.speed_unit!r}.")
        if self.speed_unit == "custom" and self.speed_custom_factor <= 0: errs.append("Custom speed factor must be positive.")
        if errs: raise ValueError(" ".join(errs))
        return self

    @property
    def speed_factor(self):
        f = SPEED_UNITS[self.speed_unit]["factor"]
        return self.speed_custom_factor if f is None else f

    @property
    def is_continuous(self):
        return self.operating_hours_per_day == 24 and int(self.operating_days_per_week) == 7

    def calendar_label(self):
        if self.is_continuous:
            return "Continuous 24h x 7d operation - modelling assumption, not an actual factory operating schedule"
        return (f"{self.operating_hours_per_day:g} h/day x {int(self.operating_days_per_week)} days/week "
                "- user-set planning calendar (not verified factory data)")

    def to_dict(self): return asdict(self)

    @classmethod
    def from_dict(cls, d): return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def fingerprint(self):
        """Changes whenever any setting changes; use as a cache/invalidations key."""
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True, default=str).encode()).hexdigest()[:12]
