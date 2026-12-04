import sys, pathlib, io
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import streamlit as st
from src import database as db, data_registry as reg
from src.state import init_state, ensure_plan, materials_view
from src import validation as val, backup as bk, procurement as proc
from src.data_loader import load_from_uploads, DataLoadError, canonical_names
from src.config import UPLOAD_DIR
from src.exports import to_csv_bytes, to_excel_bytes
import shutil
from src.ui_components import inject_css, page_header, kpi_row, badge

init_state(); inject_css(); ss = st.session_state
page_header("Data Management", "Source datasets, data origin, and the 15% simulated-record limit. Every record is tagged REAL_DATASET, SIMULATED, USER_CREATED or DERIVED.")
st_ = reg.status()
st.subheader("Data integrity monitor")
(st.success if st_["within_cap"] else st.error)(f"{st_['label']}: simulated records are {st_['simulated_pct']:.2f}% of {st_['total_operational']} operational records (limit {st_['cap_pct']}%).")
kpi_row([("Original records (REAL_DATASET)", st_["real"]), ("Simulated records", st_["simulated"]), ("Total operational records", st_["total_operational"]),
         ("Simulated percentage", f"{st_['simulated_pct']:.2f}%"), ("Room for more simulated", st_["headroom"], "Records that can still be added before the cap")])
st.dataframe(reg.origin_table(ss.raw), hide_index=True, use_container_width=True)
st.caption("Percentage = simulated / (real + simulated). User-created and derived records are excluded from the denominator so the limit cannot be loosened by creating records. "
           "The check runs before every insert or batch, and SQLite triggers repeat it, so direct writes cannot exceed the cap. Derived results (MRP, planned orders, KPIs) keep lineage and are not simulated observations.")

st.subheader("Source workbooks")
rows = [{"Workbook": k, "File": v.attrs.get("file", ""), "Rows": len(v), "Columns": v.shape[1] - 1, "Missing values": int(v.drop(columns="data_source").isna().sum().sum()), "Duplicate rows": int(v.drop(columns="data_source").duplicated().sum()), "Status": "Loaded", "Data source": "REAL_DATASET"} for k, v in ss.raw.items()]
st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
sel = st.selectbox("Preview workbook", list(ss.raw)); q = st.text_input("Search")
v = ss.raw[sel]; v = v[v.astype(str).apply(lambda c: c.str.contains(q, case=False)).any(axis=1)] if q else v
st.dataframe(v, hide_index=True, use_container_width=True, height=220)

st.subheader("Simulated records")
tabs = st.tabs(list(db.SIM_TABLES))
for tab, t in zip(tabs, db.SIM_TABLES):
    with tab:
        d = db.read_table(t); st.dataframe(d, hide_index=True, use_container_width=True)
        if len(d):
            k = reg.KEYS[t]; pick = st.selectbox(f"Delete from {t}", d[k].tolist(), key=f"del_{t}")
            if st.button("Delete simulated record", key=f"delb_{t}"):
                reg.guarded_delete(t, pick); db.log_activity("Data Management", "Simulated record deleted", f"{t}:{pick}"); st.rerun()
st.markdown("**Batch import of simulated materials (CSV)**")
st.caption("Columns: material_id, description, unit, opening_stock, safety_stock, reorder_level. The whole file is rejected if it would exceed the cap.")
up = st.file_uploader("CSV file", type="csv", key="sim_csv")
if up is not None and st.button("Import batch"):
    try:
        df = pd.read_csv(up); need = {"material_id", "description", "unit", "opening_stock", "safety_stock", "reorder_level"}
        if not need <= set(df.columns): st.error(f"Missing columns: {sorted(need - set(df.columns))}")
        else:
            reg.guarded_insert("sim_materials", df[list(need)].to_dict("records"), detail="batch import")
            db.log_activity("Data Management", "Simulated batch imported", f"{len(df)} record(s)"); st.success(f"Imported {len(df)} simulated record(s)."); st.rerun()
    except reg.SimulationCapExceeded as e: st.error(str(e))
    except Exception as e: st.error(f"Import failed and nothing was stored: {e}")

st.subheader("Audit trail of data origin")
a = db.read_table("data_audit"); st.dataframe(a.sort_values("id", ascending=False), hide_index=True, use_container_width=True, height=260)


# ---------------------------------------------------------------- validation
st.subheader("Data validation")
st.caption(f"Active dataset: {ss.dataset_source}.")
iss = val.validate_dataset(ss.raw)
if iss.empty: st.success("All validation checks passed: IDs, duplicates, numbers, machine and process references, routing relationships, processing times and order references.")
else: st.dataframe(iss, hide_index=True, use_container_width=True)

# ---------------------------------------------------------------- upload
st.subheader("Replace the dataset")
st.caption("Upload all six workbooks (names start with 1- to 6-). They are validated first and the active dataset changes only if every mandatory check passes. Activating a replacement resets demonstration changes, because order and machine IDs may differ. The original files in data/raw are never modified.")
ups = st.file_uploader("Six Excel workbooks", type="xlsx", accept_multiple_files=True, key="ds_up")
if ups:
    try:
        new_raw, tmp = load_from_uploads({u.name: u.getvalue() for u in ups}); new_iss = val.validate_dataset(new_raw)
        if val.is_valid(new_iss):
            st.success(f"Validation passed ({len(new_raw['order'])} orders, {len(new_raw['machine'])} machines)." + (" Warnings:" if len(new_iss) else ""))
            if len(new_iss): st.dataframe(new_iss, hide_index=True, use_container_width=True)
            if st.button("Activate this dataset", type="primary"):
                UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                for k, name in canonical_names().items(): shutil.copy(tmp / name, UPLOAD_DIR / name)
                db.reset_demo(); db.set_setting("active_dataset", "uploaded"); db.log_activity("Data Management", "Dataset replaced", f"{len(new_raw['order'])} orders")
                ss.clear(); st.rerun()
        else:
            st.error("The upload was rejected. The active dataset is unchanged."); st.dataframe(new_iss, hide_index=True, use_container_width=True)
    except DataLoadError as e: st.error(f"Upload rejected: {e}")
    except Exception as e: st.error(f"Upload rejected: the files could not be read ({e}).")
if ss.dataset_source != "original source" and st.button("Return to the original dataset"):
    db.reset_demo(); ss.clear(); st.rerun()

# ---------------------------------------------------------------- export and backup
st.subheader("Export and backup")
plan = ensure_plan(); mv = materials_view(plan)
from src.kpi_report import machine_table, as_frame, scheduling_kpis
from src.delivery import delivery_table
names = ss.raw["machine"].set_index("Code")["Machine Name"].to_dict()
D = delivery_table(plan["tables"]["orders_all"], plan["metrics"]["order_completion"], mv["readiness"])
sched = plan["schedule"].drop(columns=["start_time", "end_time"]).assign(start_time=plan["schedule"].start_time, end_time=plan["schedule"].end_time)
tables = {"production_orders": plan["tables"]["orders_all"].drop(columns=["status_manual"], errors="ignore"), "schedule": sched, "machine_utilisation": machine_table(plan, names),
          "inventory": mv["stock"], "procurement": mv["pos"], "kpi_report": as_frame(scheduling_kpis(plan, plan["tables"]["orders_all"])), "delivery": D,
          "activity_history": db.read_table("activity_log"), "data_audit": db.read_table("data_audit")}
cols = st.columns(3)
for i, (n, d) in enumerate(tables.items()):
    cols[i % 3].download_button(f"{n.replace('_', ' ').title()} (CSV)", to_csv_bytes(d), f"{n}.csv", "text/csv", key=f"dl_{n}")
st.download_button("Complete application-state backup (zip)", bk.build_backup(tables, ss.settings.to_dict(), ss.dataset_source), "aps_scp_backup.zip", "application/zip", type="primary")
