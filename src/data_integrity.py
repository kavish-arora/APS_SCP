"""Simulation-cap bookkeeping. Operational records = rows of the six source workbooks + user-created and simulated records.
Simulated records are counted from the application tables as they are added in later modules (none exist yet)."""
SIM_CAP_PCT = 15.0


def integrity_summary(raw, simulated=0, user_created=0):
    original = int(sum(len(df) for df in raw.values()))
    total = original + int(simulated) + int(user_created)
    pct = 100.0 * simulated / total if total else 0.0
    return {"original": original, "user_created": int(user_created), "simulated": int(simulated), "total": total,
            "simulated_pct": pct, "cap_pct": SIM_CAP_PCT, "within_cap": pct <= SIM_CAP_PCT,
            "label": "REAL DATA" if simulated == 0 else "REAL + SIMULATED DATA"}


def can_add_simulated(raw, n_new, simulated=0, user_created=0):
    s = integrity_summary(raw, simulated + n_new, user_created)
    return s["within_cap"]
