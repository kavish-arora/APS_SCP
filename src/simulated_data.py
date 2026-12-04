"""Small, internally consistent DEMONSTRATION dataset for raw materials. Every row is tagged SIMULATED and counted against the cap.
Nothing here is factory data. Rates are illustrative; stock levels are sized against the real order demand so the demo shows
healthy, low and critical items and genuine shortages."""
from . import data_registry as reg
from . import database as db

MATERIALS = [
    dict(material_id="RM-INK", description="Printing ink (simulated)", unit="kg", opening_stock=8000, safety_stock=6000, reorder_level=12000),
    dict(material_id="RM-PET", description="PET film substrate (simulated)", unit="kg", opening_stock=520000, safety_stock=40000, reorder_level=90000),
    dict(material_id="RM-PE", description="PE sealant film (simulated)", unit="kg", opening_stock=70000, safety_stock=80000, reorder_level=180000),
    dict(material_id="RM-ADH", description="Lamination adhesive (simulated)", unit="kg", opening_stock=120000, safety_stock=10000, reorder_level=22000),
    dict(material_id="RM-RESIN", description="Extrusion coating resin (simulated)", unit="kg", opening_stock=60000, safety_stock=30000, reorder_level=65000),
]
# Consumption per square metre of processed web (area = running metres x film width). Illustrative rates.
BOM = [
    dict(bom_id="B1", process_code="P1", material_id="RM-INK", basis="PER_M2_PER_COLOUR", rate_kg=0.0003),
    dict(bom_id="B2", process_code="P1", material_id="RM-PET", basis="PER_M2", rate_kg=0.0168),
    dict(bom_id="B3", process_code="P2", material_id="RM-ADH", basis="PER_M2", rate_kg=0.0035),
    dict(bom_id="B4", process_code="P2", material_id="RM-PE", basis="PER_M2", rate_kg=0.0370),
    dict(bom_id="B5", process_code="P2b", material_id="RM-ADH", basis="PER_M2", rate_kg=0.0035),
    dict(bom_id="B6", process_code="P3", material_id="RM-RESIN", basis="PER_M2", rate_kg=0.0150),
]
OFFERS = [
    dict(offer_id="O1", supplier_id="SUP-A", supplier_name="Simulated Supplier A", material_id="RM-INK", lead_time_days=14, lot_size=1000, capacity_per_month=40000),
    dict(offer_id="O2", supplier_id="SUP-B", supplier_name="Simulated Supplier B", material_id="RM-PET", lead_time_days=21, lot_size=5000, capacity_per_month=400000),
    dict(offer_id="O3", supplier_id="SUP-C", supplier_name="Simulated Supplier C", material_id="RM-PET", lead_time_days=35, lot_size=20000, capacity_per_month=900000),
    dict(offer_id="O4", supplier_id="SUP-B", supplier_name="Simulated Supplier B", material_id="RM-PE", lead_time_days=28, lot_size=10000, capacity_per_month=600000),
    dict(offer_id="O5", supplier_id="SUP-A", supplier_name="Simulated Supplier A", material_id="RM-ADH", lead_time_days=18, lot_size=1000, capacity_per_month=80000),
    dict(offer_id="O6", supplier_id="SUP-C", supplier_name="Simulated Supplier C", material_id="RM-RESIN", lead_time_days=25, lot_size=5000, capacity_per_month=300000),
]


def seed_demo(raw, path=None):
    """Registers the real-record count and inserts the demonstration records once (through the cap guard)."""
    reg.set_real_records(sum(len(v) for v in raw.values()), path)
    with db.connect(path) as c:
        done = c.execute("SELECT 1 FROM integrity_meta WHERE key='seeded'").fetchone()
    if done: return False
    reg.guarded_insert("sim_materials", MATERIALS, path, "demo seed")
    reg.guarded_insert("sim_bom", BOM, path, "demo seed")
    reg.guarded_insert("sim_supplier_offers", OFFERS, path, "demo seed")
    with db.connect(path) as c:
        c.execute("INSERT OR REPLACE INTO integrity_meta VALUES ('seeded', 1)")
    return True
