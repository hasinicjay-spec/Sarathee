"""Backup sealing. Nothing here opens a network connection."""

import os
import subprocess
from pathlib import Path

import frappe
from frappe import _


def seal_offhost_backup(source_path):
	"""Encrypt a local backup. Refuse when the destination or passphrase is unset."""
	destination = os.environ.get("BACKUP_DESTINATION", "").strip()
	passphrase = os.environ.get("BACKUP_PASSPHRASE", "")
	if not destination:
		frappe.throw(_("Off-host backup destination is unset. Refusing to copy."))
	if not passphrase:
		frappe.throw(_("Off-host backup passphrase is unset. Refusing to copy."))
	if not destination.startswith("file://"):
		frappe.throw(_("Refusing to send the backup. Set a file:// destination or leave it unset."))
	target = destination[len("file://") :]
	if not target.startswith("/") or "://" in target:
		frappe.throw(_("Refusing to send the backup. The destination is not a local file path."))
	source = Path(source_path)
	if not source.is_file():
		frappe.throw(_("Backup file {0} was not found.").format(source_path))
	output = Path(target)
	output.parent.mkdir(parents=True, exist_ok=True)
	subprocess.run(
		[
			"openssl",
			"enc",
			"-aes-256-cbc",
			"-pbkdf2",
			"-salt",
			"-in",
			str(source),
			"-out",
			str(output),
			"-pass",
			"env:BACKUP_PASSPHRASE",
		],
		check=True,
		env={**os.environ, "BACKUP_PASSPHRASE": passphrase},
	)
	return {"encrypted": str(output), "bytes": output.stat().st_size, "sent": False}
