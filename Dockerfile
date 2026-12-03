# Pinned stack:
#   ERPNext image frappe/erpnext:v16.61.0
#     Frappe 16.62.0 and ERPNext 16.61.0 are baked into that image.
#   Frappe HR v16.60.1 (compatible with Frappe >=16.60 and ERPNext >=16.50).
FROM frappe/erpnext:v16.61.0

USER frappe
WORKDIR /home/frappe/frappe-bench

ARG HRMS_REF=v16.60.1
RUN bench get-app --skip-assets --branch ${HRMS_REF} https://github.com/frappe/hrms.git

COPY --chown=frappe:frappe sarathee_erp /home/frappe/frappe-bench/apps/sarathee_erp
RUN ./env/bin/pip install --no-cache-dir -e apps/sarathee_erp \
	&& mkdir -p apps/sarathee_erp/sarathee_erp/public \
	&& ln -sfn /home/frappe/frappe-bench/apps/sarathee_erp/sarathee_erp/public \
		/home/frappe/frappe-bench/assets/sarathee_erp
