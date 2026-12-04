# Data Dictionary

Source: Tarigan, M. (2025). *Data for Flexible Packaging Scheduling*, Mendeley Data, V1,
DOI 10.17632/h66hb89k6z.1. Licence CC BY 4.0. Every sheet has a title in row 1 and the header in row 2.
Column names are kept exactly as in the workbooks (Indonesian names are translated below).
Every loaded record carries `data_source = REAL_DATASET`.

## 1-Machine.xlsx (15 rows, key: Code)
| Column | Meaning | Notes |
|---|---|---|
| No | Row number | |
| Machine Name | Machine description | Name is the only link to a process (see mapping) |
| Code | Machine ID, M1 to M15 | Primary key |
| Color | Number for printing machines only (7, 7, 9) | Blank for all other machines. Meaning not defined in the workbook |
| MinSpeed | Base speed (200 or 80) | Unit not stated; read as metres per minute |
| Ratio Speed | Speed factor of the machine (0.125 to 1) | Effective speed = MinSpeed x Ratio Speed |
| SetupTime | Setup time per job | Unit not stated; read as minutes |

## 2-Process.xlsx (6 rows, key: Code)
Code (P1, P2, P2b, P3, P4, P5) and Process name: Printing, 1st Dry Lamination, 2nd Dry Lamination, Extrusion, Slitting, Bag Making.

## 3-Routing.xlsx (7 rows, key: No)
No and Routing, a hyphen-separated sequence of process codes (e.g. P1-P2-P3-P4-P5). Sequence order is the precedence order.

## 4-Width.xlsx (7 rows on sheet 4-Width, key: No)
| Column | Meaning |
|---|---|
| No | Width number, referenced by Product Type "Lebar Bahan" |
| Tipe Press Roll | Press roll type |
| Lebar Bahan | Film width value (unit not stated) |

The file also holds copies of the other five sheets; the loader verifies they match the standalone files.

## 5-Product Type.xlsx (26 rows, key: No)
| Column | Meaning | Join |
|---|---|---|
| No | Product ID | referenced by Data Order "Tipe Produk" |
| Lebar Bahan | Film width number | -> 4-Width.No |
| Jumlah Warna | Number of print colours (5 to 9) | compared with Machine Color |
| Routing | Routing number | -> 3-Routing.No |

## 6-Data Order.xlsx (59 rows, key: No)
| Column | Meaning | Notes |
|---|---|---|
| No | Order ID | |
| Prioritas | Priority | **Direction not documented anywhere in the files** |
| Tipe Produk | Product ID | -> 5-Product Type.No (11 distinct products used) |
| Running Meter | Order length in metres | Used as the quantity |
| InDate | Order arrival date | Used as release date |
| Deadline | Due date | |
| Day | Days from InDate to Deadline | Checked: equals the date difference for all 59 rows |
| Due Dates | Day x 1440 | Checked: due time in minutes after release |

## Application fields (not in the dataset)
| Field | Rule |
|---|---|
| priority_raw | Original Prioritas value, never changed |
| urgency_rank, priority_level | Empty until the user selects a convention (HIGHER_IS_MORE_URGENT or LOWER_IS_MORE_URGENT). Ranks 1-2 High, 3 Medium, 4-5 Low |
| Priority colours | Red High, Amber Medium, Blue Low. UI convention only |
| origin | ORIGINAL for source orders; USER_CREATED for added orders |
| duration_minutes | running_meter / (MinSpeed x Ratio Speed) + SetupTime. Derived from real fields, with the unit readings above |

## Machine-to-process eligibility (inferred, reviewable)
No workbook links machines to processes. Eligibility comes from matching machine names to process names
via the alias table `MACHINE_NAME_ALIASES` in `src/config.py`:

| Process | Machines |
|---|---|
| P1 Printing | M1, M2, M3 |
| P2 and P2b Dry Lamination | M4, M5, M6 |
| P3 Extrusion | M7, M8 |
| P4 Slitting | M9 to M13 |
| P5 Bag Making | M14, M15 |

Each mapping row stores its evidence text and basis `NAME_MATCH`.

## Modelling assumption: Printer Colour Capacity (requires validation)
The `Color` column is not defined in the dataset documentation or in the Asporva brochure.
Reading it as the maximum number of print colours a printer can run is a **modelling assumption, not a verified source fact**.
It must be validated with the dataset author or a manufacturing domain expert before any result is relied on.

App setting: **Enforce Printer Colour Capacity**, default ON.
- ON: a printer is eligible only when its Color value is greater than or equal to the product's colour count (Jumlah Warna).
- OFF: the compatibility constraint is ignored. OFF schedules are a relaxed-constraint sensitivity analysis, not a verified feasible production plan.
- The rule applies only to printers (process P1) with a valid Color value (a positive number). A missing or invalid value is never read as 0 or as unlimited: the rule is not applied to that printer and its operations are flagged `NOT_APPLIED_NO_VALID_COLOR`.
- Every operation row stores `colour_rule` (APPLIED, NOT_APPLIED_OFF, NOT_APPLIED_NO_VALID_COLOR, N/A).
- Film width has no machine-level field, so it is not used for machine eligibility.

Consequence with the rule ON (reported, not resolved): 35 of 59 orders can only be printed on M3. The bottleneck is not relieved by adding capacity, extending the horizon silently, or dropping orders.

Note on the horizon: 61 days is the longest order lead time (max of Day). The span from the first release date to the last deadline is 64 days. The horizon is a setting; reports state which one they use. Machines are treated as available 24 hours a day because the dataset has no machine calendars.

## Planning settings and unit assumptions
All internal calculations are in minutes. Hours and days are display conversions only.

| Item | Setting / value | Status |
|---|---|---|
| SetupTime unit | minutes | Supported by the associated research paper |
| MinSpeed unit | Setting `speed_unit`: metres per minute (working default), metres per hour, or a custom factor | **Unverified assumption.** Not stated in the workbook header, values, comments or properties. Original MinSpeed and Ratio Speed values are preserved |
| Planning calendar | Continuous 24 h/day, 7 days/week (default) | Modelling assumption, not an actual factory operating schedule |
| Operating hours/day, days/week, start hour | Settings page; days are counted Monday first (5 = Mon-Fri) | User-set |

Nominal availability per machine: available minutes = operating hours/day x 60 x planning days, where planning days is the number of
operating days inside the planning horizon (equal to the calendar days when operating 7 days/week).
Net availability subtracts recorded downtime. Overlapping downtime intervals are merged first, so no time is counted twice,
and downtime that falls entirely outside operating hours removes nothing.
A machine marked unavailable has net availability 0 and status UNAVAILABLE.

Scheduling runs on an operating-time axis (minutes the plant is open). An operation may pause outside operating hours and resume.
Capacity, utilisation, makespan, bottleneck status and tardiness are recomputed from the settings on every plan run.
Bottleneck status per machine: OVERLOADED (assigned minutes exceed net available minutes in the horizon), AT_RISK (above 90%), NORMAL;
the machine with the highest load ratio is flagged as the bottleneck.

## Priority fields (frozen application convention)
| Field | Meaning |
|---|---|
| priority_raw | Original `Prioritas` value from 6-Data Order.xlsx. Direction is undocumented (checked sheet text, comments, properties). Never changed |
| priority_assigned | Application priority: 5 Critical (red), 4 High (orange), 3 Medium (yellow), 2 Low (blue), 1 Lowest (grey). Starts equal to priority_raw (an application decision, not a statement about the dataset); users may change it |
| urgency_rank | 6 - priority_assigned; rank 1 is the most urgent. Used by Priority-Based scheduling |
| priority_level | Name of the level. Priority-Based scheduling, Production Orders and Gantt colours all use this one mapping (`src/config.py`) |

## Data origin tags and the simulation cap
| Origin | What it is | In the cap denominator |
|---|---|---|
| REAL_DATASET | Rows of the six source workbooks (120) | yes |
| SIMULATED | Generated demonstration records: material master, BOM rows, supplier offers (17 at start) | yes, and counted against the 15% limit |
| USER_CREATED | Orders, stock transactions, reservations and manual purchase orders entered by the user | no |
| DERIVED | Calculated results with lineage (MRP output, planned purchase orders) | no |

Simulated percentage = simulated / (real + simulated), limit 15% (at most 21 simulated records while real = 120). The check runs before every insert or batch and is repeated by SQLite triggers; a batch is rejected whole. Every change is written to `data_audit`.

## Simulated material data (demonstration only, not factory data)
- `sim_materials`: material ID, description, unit (kg), opening stock, safety stock, reorder level.
- `sim_bom`: kg per square metre of web (per colour for ink) by process. Area = running metres x film width / 1000; film width unit (assumed millimetres) is unverified.
- `sim_supplier_offers`: supplier, material, lead time (days), lot size, monthly capacity.
- Stock on hand = opening stock + inventory transactions (receipts, adjustments, issues). Reserved = outstanding reservations. Available = on hand - reserved.
- MRP: need date = start of the order's operation for that process (release date if unscheduled). Usable stock = on hand - reserved - safety stock. Net requirement = gross - reservations - usable stock - scheduled receipts (Created or In Transit purchase orders). Planned order quantity covers the time-phased peak deficit, rounded up to the lot size.
