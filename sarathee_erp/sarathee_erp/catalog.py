"""Styles, categories, roll identity, barcodes, and kg-to-yard conversion."""

import frappe
from frappe import _
from frappe.utils import flt

from sarathee_erp.access import as_system, require_stock_role, require_warehouse
from sarathee_erp.code128 import encode
from sarathee_erp.constants import COMPANY, ITEM_GROUP

ITEM_GROUPS = (
	"Fabric",
	"Trims",
	"Buttons",
	"Zips",
	"Packaging",
	"WIP",
	"Finished Garments",
	"Seconds",
	"Scrap",
)
UOMS = ("Yard", "Meter", "Kg", "Nos", "Pack")
ATTRIBUTES = {
	"Size": ("S", "M", "L"),
	"Colour": ("Indigo", "Black"),
	"Wash": ("Rinse", "Raw"),
	"Fit": ("Slim", "Regular"),
	"Length": ("Regular", "Long"),
}
TEMPLATE = "DENIM-STYLE"


def ensure_catalog():
	for name in UOMS:
		if not frappe.db.exists("UOM", name):
			frappe.get_doc({"doctype": "UOM", "uom_name": name}).insert(ignore_permissions=True)
	for name in ITEM_GROUPS:
		if frappe.db.exists("Item Group", name):
			continue
		frappe.get_doc(
			{
				"doctype": "Item Group",
				"item_group_name": name,
				"parent_item_group": "All Item Groups",
				"is_group": 0,
			}
		).insert(ignore_permissions=True)
	for attribute, values in ATTRIBUTES.items():
		if frappe.db.exists("Item Attribute", attribute):
			doc = frappe.get_doc("Item Attribute", attribute)
		else:
			doc = frappe.get_doc(
				{"doctype": "Item Attribute", "attribute_name": attribute, "item_attribute_values": []}
			)
		existing = {row.attribute_value for row in doc.get("item_attribute_values") or []}
		changed = False
		for value in values:
			if value not in existing:
				doc.append(
					"item_attribute_values",
					{"attribute_value": value, "abbr": f"{attribute[:2]}{value[:4]}".upper()},
				)
				changed = True
		if doc.is_new():
			doc.insert(ignore_permissions=True)
		elif changed:
			doc.save(ignore_permissions=True)
	_ensure_template()
	_ensure_bucket_warehouses()
	_ensure_charge_accounts()


def create_style_variant(sku, barcode, size, colour, wash, fit, length):
	"""Create one sellable variant. SKU and Code 128 value must be unique."""
	require_stock_role()
	ensure_catalog()
	sku = (sku or "").strip()
	barcode = (barcode or "").strip()
	if not sku or not barcode:
		frappe.throw(_("A variant needs a SKU and a barcode."))
	if frappe.db.exists("Item", sku):
		frappe.throw(_("SKU {0} already exists.").format(sku))
	if frappe.db.exists("Item Barcode", {"barcode": barcode}):
		frappe.throw(_("Barcode {0} already exists.").format(barcode))
	encode(barcode)
	attributes = {
		"Size": size,
		"Colour": colour,
		"Wash": wash,
		"Fit": fit,
		"Length": length,
	}
	for attribute, value in attributes.items():
		if not frappe.db.exists("Item Attribute Value", {"parent": attribute, "attribute_value": value}):
			frappe.throw(_("{0} is not a {1} value.").format(value, attribute))

	def insert():
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": sku,
				"item_name": sku,
				"item_group": "Finished Garments",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"has_batch_no": 1,
				"create_new_batch": 0,
				"variant_of": TEMPLATE,
				"attributes": [
					{"attribute": attribute, "attribute_value": value} for attribute, value in attributes.items()
				],
				"barcodes": [{"barcode": barcode}],
			}
		)
		item.insert(ignore_permissions=True)
		return item

	item = as_system(insert)
	return {"sku": item.item_code, "barcode": barcode, "attributes": attributes, "symbology": "code128"}


def set_material_factor(item_code, from_uom, to_uom, factor):
	require_stock_role()
	if flt(factor) <= 0:
		frappe.throw(_("A conversion factor has to be greater than zero."))
	key = f"{item_code}::{from_uom}::{to_uom}"
	name = frappe.db.get_value("Material Conversion", {"conversion_key": key}, "name")
	if name:
		frappe.db.set_value("Material Conversion", name, "factor", flt(factor))
		return name
	doc = frappe.get_doc(
		{
			"doctype": "Material Conversion",
			"item_code": item_code,
			"from_uom": from_uom,
			"to_uom": to_uom,
			"factor": flt(factor),
			"conversion_key": key,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def convert_kg_to_yards(item_code, kilograms, roll_id=None):
	"""Use a measured roll, else a factor stored for this item. Never a global guess."""
	require_stock_role()
	kilograms = flt(kilograms)
	if kilograms <= 0:
		frappe.throw(_("Kilograms must be greater than zero."))
	if roll_id and frappe.db.exists("Fabric Roll", roll_id):
		roll = frappe.get_doc("Fabric Roll", roll_id)
		if flt(roll.weight_kg) and flt(roll.original_length):
			yards = flt(kilograms * flt(roll.original_length) / flt(roll.weight_kg), 3)
			return {"yards": yards, "basis": "measured_roll", "roll_id": roll_id}
	factor = frappe.db.get_value(
		"Material Conversion",
		{"item_code": item_code, "from_uom": "Kg", "to_uom": "Yard"},
		"factor",
	)
	if factor:
		return {"yards": flt(kilograms * flt(factor), 3), "basis": "material_factor", "factor": flt(factor)}
	frappe.throw(
		_("Kg to yard conversion needs a measured roll or a material-specific factor."),
		frappe.ValidationError,
	)


def lookup_barcode(barcode, warehouse=None):
	"""Keyboard wedge and manual entry share this. Several batches stay distinct."""
	require_stock_role()
	if warehouse:
		require_warehouse(warehouse)
	barcode = (barcode or "").strip()
	if not barcode:
		frappe.throw(_("Enter a barcode."))
	item_code = frappe.db.get_value("Item Barcode", {"barcode": barcode}, "parent")
	exact_batch = None
	if not item_code and frappe.db.exists("Batch", barcode):
		exact_batch = barcode
		item_code = frappe.db.get_value("Batch", barcode, "item")
	if not item_code and frappe.db.exists("Fabric Roll", barcode):
		exact_batch = frappe.db.get_value("Fabric Roll", barcode, "batch") or barcode
		item_code = frappe.db.get_value("Fabric Roll", barcode, "item_code")
	if not item_code:
		frappe.throw(_("No variant, roll, or batch matches {0}.").format(barcode))
	batches = _batches(item_code, warehouse)
	if exact_batch:
		batches = [row for row in batches if row["batch_no"] == exact_batch] or [
			{"batch_no": exact_batch, "qty": 0, "warehouse": warehouse}
		]
	item = frappe.db.get_value("Item", item_code, ["item_code", "item_name", "stock_uom", "variant_of"], as_dict=True)
	return {
		"barcode": barcode,
		"item_code": item.item_code,
		"item_name": item.item_name,
		"stock_uom": item.stock_uom,
		"variant_of": item.variant_of,
		"exact_batch": exact_batch or (batches[0]["batch_no"] if len(batches) == 1 else None),
		"batches": batches,
	}


def label_data(codes, layout="thermal"):
	require_stock_role()
	if isinstance(codes, str):
		codes = [codes]
	labels = [encode(code) for code in codes if code]
	if layout not in ("thermal", "a4"):
		frappe.throw(_("Label layout must be thermal or a4."))
	return {
		"layout": layout,
		"labels": [
			{
				"text": label["text"],
				"symbology": "code128",
				"modules": label["modules"],
				"svg": label["svg_thermal"] if layout == "thermal" else label["svg_a4"],
			}
			for label in labels
		],
	}


def _batches(item_code, warehouse=None):
	filters = {"item": item_code}
	names = frappe.get_all("Batch", filters=filters, pluck="name")
	rows = []
	for name in names:
		qty_filters = {"batch_no": name, "is_cancelled": 0}
		if warehouse:
			qty_filters["warehouse"] = warehouse
		qty = frappe.db.sql(
			"""
			select ifnull(sum(qty), 0) from `tabSerial and Batch Entry`
			where batch_no = %s and ifnull(is_cancelled, 0) = 0
			{warehouse_clause}
			""".format(warehouse_clause="and warehouse = %s" if warehouse else ""),
			(name, warehouse) if warehouse else (name,),
		)[0][0]
		rows.append({"batch_no": name, "qty": flt(qty), "warehouse": warehouse})
	return rows


def _ensure_template():
	if frappe.db.exists("Item", TEMPLATE):
		return
	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": TEMPLATE,
			"item_name": "Denim Style",
			"item_group": "Finished Garments" if frappe.db.exists("Item Group", "Finished Garments") else ITEM_GROUP,
			"stock_uom": "Nos",
			"has_variants": 1,
			"variant_based_on": "Item Attribute",
			"attributes": [{"attribute": attribute} for attribute in ATTRIBUTES],
		}
	).insert(ignore_permissions=True)


def _ensure_bucket_warehouses():
	from sarathee_erp.setup import warehouse_for

	parent = frappe.db.get_value(
		"Warehouse", {"company": COMPANY, "is_group": 1, "warehouse_name": "All Warehouses"}
	)
	stock = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_name": "Stock In Hand", "is_group": 0}, "name"
	)
	for label in ("Damaged", "Quarantine"):
		if frappe.db.exists("Warehouse", {"warehouse_name": label, "company": COMPANY}):
			continue
		doc = {
			"doctype": "Warehouse",
			"warehouse_name": label,
			"company": COMPANY,
			"is_group": 0,
			"parent_warehouse": parent,
		}
		if stock:
			doc["account"] = stock
		frappe.get_doc(doc).insert(ignore_permissions=True)
	# Touch the helper so a missing transit warehouse fails during setup, not during a transfer.
	warehouse_for("Goods In Transit")


def _ensure_charge_accounts():
	freight = frappe.db.get_value(
		"Account",
		{"company": COMPANY, "account_name": "Freight and Forwarding Charges", "is_group": 0},
		["name", "parent_account"],
		as_dict=True,
	)
	if not freight:
		return
	for account_name in (
		"Import Duty",
		"Import Insurance",
		"Import Clearance",
		"Inland Transport",
	):
		if frappe.db.exists("Account", {"company": COMPANY, "account_name": account_name, "is_group": 0}):
			continue
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": account_name,
				"parent_account": freight.parent_account,
				"company": COMPANY,
				"is_group": 0,
				"root_type": "Expense",
				"report_type": "Profit and Loss",
			}
		).insert(ignore_permissions=True)
	# Recoverable tax sits with other current assets when that group exists.
	asset_parent = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_name": "Current Assets", "is_group": 1}
	) or frappe.db.get_value(
		"Account", {"company": COMPANY, "root_type": "Asset", "is_group": 1}
	)
	if asset_parent and not frappe.db.exists(
		"Account", {"company": COMPANY, "account_name": "Recoverable Import Tax", "is_group": 0}
	):
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": "Recoverable Import Tax",
				"parent_account": asset_parent,
				"company": COMPANY,
				"is_group": 0,
				"root_type": "Asset",
				"report_type": "Balance Sheet",
			}
		).insert(ignore_permissions=True)


def charge_account(account_name):
	name = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_name": account_name, "is_group": 0}, "name"
	)
	if not name:
		frappe.throw(_("Account {0} is not set up.").format(account_name))
	return name


