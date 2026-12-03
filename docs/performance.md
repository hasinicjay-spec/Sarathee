# Barcode lookup

Measured on 3 December 2026 inside the local backend container, after loading 10,000 variants and 100,000 stock rows (10 movements on each variant). The rows were deleted after the run. Sarathee Denim stock and the LKR 3,500 invoice were left in place.

The lookup is `sarathee_erp.catalog.lookup_barcode`, called as `clerk@sarathee.local`. One barcode in the middle of the set was read 100 times on one thread, then by 20 threads at once (5 reads each, 100 reads).

| Run | p95 |
| --- | --- |
| One reader, 100 lookups | 4.59 ms |
| 20 concurrent readers, 100 lookups | 48.88 ms |

Machine: Linux 6.12.113+ x86_64, Intel Xeon, 4 CPUs, 15 GiB RAM. The hostname inside the container was `dd284ee74108`. This is the build VM, not a shop server and not a production host.

`tabItem Barcode.barcode` and `tabSerial and Batch Entry.batch_no` are already indexed. No further index change is required for this volume on this machine.

Still required before go-live: repeat this measurement on the machine that will serve the shops. Staging and production were not measured. If the 20-reader p95 on that machine is slow enough that a till waits on it, cache the on-hand quantity instead of summing every movement at read time.
