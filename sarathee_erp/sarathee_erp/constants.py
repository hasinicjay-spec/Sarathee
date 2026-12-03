"""Shared names for the single Sarathee Denim company."""

COMPANY = "Sarathee Denim"
ABBR = "SD"
COUNTRY = "Sri Lanka"
CURRENCY = "LKR"
TIMEZONE = "Asia/Colombo"
SUPPLIER_CURRENCY = "USD"
ITEM_CODE = "DENIM-FABRIC"
UOM = "Yard"
SUPPLIER = "Sample Denim Mill"
SUPPLIER_GROUP = "Fabric Mills"
ITEM_GROUP = "Fabric"

# Local development password for the seeded staff logins. Not a production secret.
DEV_PASSWORD = "SaratheeDev#2026"

LOCATIONS = (
	"Retail Shop",
	"Wholesale Shop 1",
	"Wholesale Shop 2",
	"Garment Factory",
	"Head Office",
)

RECEIPT_ROLES = ("Stock Clerk", "Purchasing Officer", "Director")
STAFF_ROLES = RECEIPT_ROLES + ("User Administrator",)
