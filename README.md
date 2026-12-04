# APS&SCP - Advanced Planning & Scheduling and Supply Chain Planning

Academic minor-project demonstration of an integrated manufacturing planning platform (Python, Streamlit, SQLite, Plotly).
It schedules production orders on machines with finite capacity, lets you change orders, machines, inventory and purchasing, and shows how
each change flows through scheduling, resources, materials, supply chain and delivery. It is a simplified teaching tool, not production software.

## Run locally
```bash
git clone <repository-url>        # or unzip the project folder
cd APS_SCP
pip install -r requirements.txt
streamlit run app.py
```
Python 3.10 or newer. The database (`database/aps_scp.db`) is created and seeded automatically on first start
(`python database/init_db.py` does the same from the command line). No external services or API keys are needed.

## Deploy on Streamlit Community Cloud
1. Push the project folder to a GitHub repository (the six source workbooks in `data/raw/` must be included; `.gitignore` already excludes the database and uploads).
2. On share.streamlit.io choose **New app**, select the repository and branch, and set the main file to `app.py`.
3. Streamlit installs `requirements.txt` automatically. Deploy.
4. Note: Community Cloud storage is temporary, so saved changes reset when the app restarts. All paths are relative to the project folder.

## Data and attribution
Primary dataset: Tarigan, M. (2025). *Data for Flexible Packaging Scheduling*, Mendeley Data, V1, DOI 10.17632/h66hb89k6z.1, licence CC BY 4.0
(https://data.mendeley.com/datasets/h66hb89k6z/1). The six workbooks in `data/raw/` are never modified. See `data_dictionary.md` for every column and field mapping.
The planning design follows the capabilities described in the Asporva APS + SCP brochure; this project is independent of it.

## Modules
| Page | What it does |
|---|---|
| Guided Demo | Three scripted scenarios on copies/in memory; live data is untouched |
| Executive Dashboard | Live KPIs, status/utilisation/workload/priority charts, alerts with links, recent activity |
| Production Orders | View, add, edit orders; user orders stay separate from source records; Schedule This Order; material readiness |
| Production Scheduling (APS) | FCFS, SPT, EDD and Priority-Based dispatching, finite-capacity Gantt, manual edits with validation, locks, export |
| Schedule Optimisation | Compare the four rules, pick the best for an objective, what-if scenarios (breakdown, urgent order, capacity, priority) |
| Resource Management | Machine availability, breakdown events and capacity changes with an impact preview before commit |
| Inventory Management | Stock, reservations, receipts, adjustments, safety stock, shortage detection |
| MRP & Procurement | Time-phased MRP, planned purchase orders, supplier lead times, purchase-order lifecycle, receipts |
| Supply Chain Planning | Supplier-to-delivery flow, supply-demand balance, alerts |
| Delivery Management | On Track / At Risk / Delayed / Completed from the schedule |
| KPI Analytics | Production, machine, scheduling, inventory and delivery KPIs with Excel/CSV export |
| Data Management | Integrity monitor, validation, validated dataset replacement, exports, full backup |
| Settings | Planning calendar, speed unit, setup, colour-capacity switch, assumption register |

## Planning assumptions (read before presenting)
- **Priority.** The workbook's `Prioritas` direction is undocumented. It is preserved as `priority_raw`. The application field uses a fixed scale
  (5 Critical red, 4 High orange, 3 Medium yellow, 2 Low blue, 1 Lowest grey) and starts equal to the original value.
- **Machine-process mapping.** No key exists; machines are matched to processes by name (alias table in `src/config.py`).
- **Printer colour capacity** (`Color` >= product colours) is a modelling assumption needing validation with the dataset author. Switch: *Enforce Printer Colour Capacity*. With it ON, 35 of 59 orders can only print on M3, which overloads that machine; OFF results are a relaxed sensitivity analysis, not a feasible plan.
- **Speed unit** is not stated in the data; metres per minute is the working default (setting). **Setup time** is in minutes (supported by the associated paper). **Film width** unit is assumed to be millimetres.
- **Calendar.** Continuous 24 h x 7 d is a modelling assumption, not a real factory schedule. Operating hours and days are settings; capacity = hours/day x 60 x operating days, minus merged downtime.
- **Simulated data.** Raw materials, BOM rates, supplier offers and opening stock are SIMULATED demonstration records (17 at start, 12.4% of operational records; the cap is 15%). Real = REAL_DATASET, user entries = USER_CREATED, calculations = DERIVED (not counted). The cap is enforced before every insert and by database triggers.

## Scheduling method
Dispatching-rule heuristic on an operating-time axis: ready operations are ranked by the chosen rule (ties: order id, then operation number), assigned to the machine with the earliest completion (or balanced load) in the first free gap, respecting precedence, release dates, downtime, unavailable machines and locked assignments. The result is the best schedule found by the heuristic, not a proven optimum.

## Tests
```bash
pytest -q
```
Covers data loading and relationships, the simulation cap (including direct SQL bypass attempts), the scheduler and its constraints, the manual-edit validator, resource scenarios, optimisation, MRP and procurement, the end-to-end order-to-receipt workflow, validation and upload, KPIs, demo isolation, and page-level UI runs.

## Demonstration script
1. **Priority change:** Production Orders, raise an order's priority; Production Scheduling, select Priority-Based, Generate; the order moves earlier.
2. **Machine breakdown:** Resource Management, preview "mark unavailable" on a slitting machine; commit; the Gantt and utilisation update.
3. **Inventory shortage:** Inventory Management, lower a material's stock; MRP & Procurement shows the shortage and a recommendation.
4. **Purchase receipt:** generate planned purchase orders, mark one Created, In Transit, then record the receipt; stock and readiness update.
5. **Urgent order:** add a Critical order, press Schedule This Order, read the impact on existing orders.
Or use the **Guided Demo** page, which runs three scenarios on copies and has a Reset demo button.

## Known limitations
- The dataset has no machine calendars, material data, suppliers, transport or history, so those parts are simulated or absent; no trends are shown and no OEE is computed.
- Material readiness is reported but does not constrain the scheduler.
- Drag-and-drop on the Gantt is not implemented; edits use a validated selection-based editor.
- The scheduler is a heuristic; with the colour-capacity assumption ON the data is heavily overloaded on M3, so many orders are late by design.
- Operations may pause outside operating hours and resume; there is no sequence-dependent setup.
- Community Cloud storage is not persistent.

## Project structure
```
app.py  app_pages/ (one file per page; not named pages/ so Streamlit does not auto-list them)  src/ (data, scheduling, materials, KPIs; no Streamlit in the engines)
data/raw/ (source workbooks)  database/  tests/  tools/constraint_report.py  assets/  data_dictionary.md
```
