"""Measure barcode lookup against a large temporary catalogue. Rolls the rows back out."""

import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import frappe
from frappe.utils import flt

from sarathee_erp.catalog import lookup_barcode


def measure_barcode_lookup(variants=10000, movements=100000, samples=40, readers=20):
	"""Load about 10,000 variants and 100,000 stock rows, then time one-barcode reads."""
	variants = int(variants)
	movements = int(movements)
	samples = int(samples)
	readers = int(readers)
	token = uuid.uuid4().hex[:8]
	item_codes = [f"PERF-{token}-{index:05d}" for index in range(variants)]
	batches = [f"PERFB-{token}-{index:05d}" for index in range(variants)]
	barcodes = [f"PF{token}{index:05d}" for index in range(variants)]
	per_batch = max(1, movements // variants)
	try:
		_insert_catalogue(item_codes, batches, barcodes, per_batch)
		frappe.db.commit()
		target = barcodes[variants // 2]
		sequential = _time_reads(target, samples)
		concurrent = _time_concurrent(target, readers, max(2, samples // readers))
		return {
			"variants": variants,
			"stock_rows": variants * per_batch,
			"machine": _machine(),
			"sequential_p95_ms": _percentile(sequential, 95),
			"sequential_samples": len(sequential),
			"concurrent_readers": readers,
			"concurrent_p95_ms": _percentile(concurrent, 95),
			"concurrent_samples": len(concurrent),
			"barcode_checked": target,
			"found_item": lookup_barcode(target)["item_code"],
		}
	finally:
		_delete_catalogue(token)
		frappe.db.commit()


def _insert_catalogue(item_codes, batches, barcodes, per_batch):
	now = frappe.utils.now()
	items = []
	codes = []
	batch_rows = []
	for item_code, batch, barcode in zip(item_codes, batches, barcodes, strict=True):
		items.append((item_code, item_code, item_code, "Nos", 0, now, now, "Administrator"))
		codes.append((f"BC-{barcode}", barcode, item_code, "Item", "barcodes", 1, now, now, "Administrator"))
		batch_rows.append((batch, batch, item_code, now, now, "Administrator"))
	_chunks(
		"""
		insert into tabItem
			(name, item_code, item_name, stock_uom, disabled, creation, modified, owner)
		values (%s, %s, %s, %s, %s, %s, %s, %s)
		""",
		items,
	)
	_chunks(
		"""
		insert into `tabItem Barcode`
			(name, barcode, parent, parenttype, parentfield, idx, creation, modified, owner)
		values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
		""",
		codes,
	)
	_chunks(
		"""
		insert into tabBatch (name, batch_id, item, creation, modified, owner)
		values (%s, %s, %s, %s, %s, %s)
		""",
		batch_rows,
	)
	warehouse = "Garment Factory - SD"
	movements = []
	for batch in batches:
		for step in range(per_batch):
			movements.append(
				(
					f"SBE-{batch}-{step}",
					batch,
					1,
					warehouse,
					0,
					"Stock Entry",
					f"PERF-{batch}",
					now,
					now,
					"Administrator",
				)
			)
	_chunks(
		"""
		insert into `tabSerial and Batch Entry`
			(name, batch_no, qty, warehouse, is_cancelled, voucher_type, voucher_no, creation, modified, owner)
		values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
		""",
		movements,
	)


def _chunks(query, rows, size=1000):
	for start in range(0, len(rows), size):
		_executemany(query, rows[start : start + size])


def _executemany(query, rows):
	if not rows:
		return
	frappe.db.sql("select 1")
	cursor = frappe.db._cursor
	cursor.executemany(query, rows)


def _delete_catalogue(token):
	like = f"%{token}%"
	frappe.db.sql("delete from `tabSerial and Batch Entry` where batch_no like %s", like)
	frappe.db.sql("delete from tabBatch where name like %s", f"PERFB-{token}-%")
	frappe.db.sql("delete from `tabItem Barcode` where barcode like %s", f"PF{token}%")
	frappe.db.sql("delete from tabItem where name like %s", f"PERF-{token}-%")


def _time_reads(barcode, samples):
	frappe.set_user("clerk@sarathee.local")
	timings = []
	for _ in range(samples):
		started = time.perf_counter()
		found = lookup_barcode(barcode)
		timings.append((time.perf_counter() - started) * 1000)
		if found["item_code"] is None:
			raise RuntimeError("lookup missed the seeded barcode")
	return timings


def _time_concurrent(barcode, readers, each):
	site = frappe.local.site
	sites_path = frappe.local.sites_path

	def read(_slot):
		frappe.init(site=site, sites_path=sites_path)
		frappe.connect()
		try:
			frappe.set_user("clerk@sarathee.local")
			timings = []
			for _ in range(each):
				started = time.perf_counter()
				lookup_barcode(barcode)
				timings.append((time.perf_counter() - started) * 1000)
			return timings
		finally:
			frappe.destroy()

	with ThreadPoolExecutor(max_workers=readers) as pool:
		packed = list(pool.map(read, range(readers)))
	return [sample for group in packed for sample in group]


def _percentile(samples, percentile):
	ordered = sorted(flt(sample) for sample in samples)
	if not ordered:
		return None
	rank = max(0, int(round((percentile / 100) * len(ordered) + 0.499999) ) - 1)
	rank = min(rank, len(ordered) - 1)
	return round(ordered[rank], 2)


def _machine():
	mem_kb = 0
	try:
		with open("/proc/meminfo", encoding="utf-8") as handle:
			for line in handle:
				if line.startswith("MemTotal:"):
					mem_kb = int(line.split()[1])
					break
	except OSError:
		mem_kb = 0
	return {
		"hostname": os.uname().nodename,
		"system": f"{os.uname().sysname} {os.uname().release} {os.uname().machine}",
		"cpus": os.cpu_count(),
		"mem_mb": int(mem_kb / 1024) if mem_kb else None,
	}
