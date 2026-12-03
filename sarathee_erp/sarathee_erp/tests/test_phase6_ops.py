"""Phase 6: owner flag matches the server check, and off-host backup fails closed."""

import os
import subprocess
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

from sarathee_erp.ops import seal_offhost_backup
from sarathee_erp.receiving import session_context
from sarathee_erp.setup import ensure_site


class TestPhase6Ops(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_site()

	def test_owner_navigation_follows_the_server_check(self):
		frappe.set_user("director@sarathee.local")
		self.assertTrue(session_context()["can_owner"])
		frappe.set_user("cashier@sarathee.local")
		self.assertFalse(session_context()["can_owner"])
		frappe.set_user("clerk@sarathee.local")
		self.assertFalse(session_context()["can_owner"])

	def test_offhost_backup_fails_closed_and_stays_local(self):
		source = Path("/tmp/sarathee-phase6-plain.txt")
		source.write_text("invoice outstanding 3500", encoding="utf-8")
		previous = {key: os.environ.get(key) for key in ("BACKUP_DESTINATION", "BACKUP_PASSPHRASE")}
		try:
			os.environ["BACKUP_DESTINATION"] = ""
			os.environ["BACKUP_PASSPHRASE"] = "local-only"
			with self.assertRaises(frappe.ValidationError):
				seal_offhost_backup(str(source))
			os.environ["BACKUP_DESTINATION"] = "file:///tmp/sarathee-phase6.enc"
			os.environ["BACKUP_PASSPHRASE"] = ""
			with self.assertRaises(frappe.ValidationError):
				seal_offhost_backup(str(source))
			os.environ["BACKUP_DESTINATION"] = "s3://example-bucket/backup"
			os.environ["BACKUP_PASSPHRASE"] = "local-only"
			with self.assertRaises(frappe.ValidationError):
				seal_offhost_backup(str(source))
			output = Path("/tmp/sarathee-phase6.enc")
			output.unlink(missing_ok=True)
			os.environ["BACKUP_DESTINATION"] = "file:///tmp/sarathee-phase6.enc"
			os.environ["BACKUP_PASSPHRASE"] = "local-only"
			sealed = seal_offhost_backup(str(source))
			self.assertFalse(sealed["sent"])
			ciphertext = output.read_bytes()
			self.assertNotIn(b"3500", ciphertext)
			plain = subprocess.run(
				[
					"openssl",
					"enc",
					"-d",
					"-aes-256-cbc",
					"-pbkdf2",
					"-in",
					str(output),
					"-pass",
					"env:BACKUP_PASSPHRASE",
				],
				check=True,
				capture_output=True,
				env={**os.environ, "BACKUP_PASSPHRASE": "local-only"},
			)
			self.assertEqual(plain.stdout, b"invoice outstanding 3500")
		finally:
			for key, value in previous.items():
				if value is None:
					os.environ.pop(key, None)
				else:
					os.environ[key] = value
			source.unlink(missing_ok=True)
			Path("/tmp/sarathee-phase6.enc").unlink(missing_ok=True)
