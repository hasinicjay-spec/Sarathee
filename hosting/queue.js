export const SCHEMA = `
CREATE TABLE IF NOT EXISTS sarathee_job (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  kind VARCHAR(64) NOT NULL,
  payload JSON NOT NULL,
  status VARCHAR(32) NOT NULL,
  attempts INT NOT NULL DEFAULT 0,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_job_idempotency (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
`;

export const SELECT_BY_KEY = "SELECT id, status FROM sarathee_job WHERE idempotency_key = ?";
export const INSERT_JOB =
	"INSERT INTO sarathee_job (idempotency_key, kind, payload, status) VALUES (?, ?, ?, 'queued')";
export const SELECT_DUE =
	"SELECT id, idempotency_key, kind, payload, status, attempts FROM sarathee_job WHERE status IN ('queued', 'ambiguous') ORDER BY id ASC LIMIT ?";
export const UPDATE_STATUS = "UPDATE sarathee_job SET status = ?, attempts = attempts + 1 WHERE id = ?";

export async function ensureJobs(query) {
	await query(SCHEMA);
}

export async function enqueueJob(query, job) {
	const existing = await query(SELECT_BY_KEY, [job.idempotencyKey]);
	if (existing.length) {
		return { duplicate: true, id: existing[0].id, status: existing[0].status };
	}
	try {
		await query(INSERT_JOB, [job.idempotencyKey, job.kind, JSON.stringify(job.payload ?? {})]);
	} catch (error) {
		if (error && error.code !== "ER_DUP_ENTRY") throw error;
	}
	const rows = await query(SELECT_BY_KEY, [job.idempotencyKey]);
	return { duplicate: false, id: rows[0].id, status: rows[0].status };
}

function payloadOf(row) {
	if (row.payload && typeof row.payload === "object") return row.payload;
	return JSON.parse(row.payload || "{}");
}

async function sendSms(payload, textitKey, fetchImpl) {
	const controller = new AbortController();
	const timer = setTimeout(() => controller.abort(), 20000);
	try {
		const response = await fetchImpl("https://api.textit.biz/", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-API-VERSION": "v1",
				Authorization: `Basic ${Buffer.from(`${textitKey}:`).toString("base64")}`,
				"Idempotency-Key": payload.idempotency_key,
			},
			body: JSON.stringify({ to: payload.to, text: payload.text }),
			signal: controller.signal,
		});
		if (!response.ok) {
			const error = new Error("provider rejected the message");
			error.permanent = response.status >= 400 && response.status < 500;
			throw error;
		}
		return "accepted";
	} catch (error) {
		if (error && (error.name === "AbortError" || error.name === "TimeoutError")) return "ambiguous";
		throw error;
	} finally {
		clearTimeout(timer);
	}
}

export async function drainJobs(query, { limit = 20, textitKey = "", fetchImpl = globalThis.fetch } = {}) {
	const due = await query(SELECT_DUE, [limit]);
	const results = [];
	for (const row of due) {
		if (row.status === "ambiguous") {
			results.push({ id: row.id, status: "ambiguous", sent: false });
			continue;
		}
		const payload = payloadOf(row);
		let next = "queued";
		let sent = false;
		if (row.kind === "sms" && payload.opted_out) {
			next = "opted_out";
		} else if (row.kind === "sms" && textitKey) {
			try {
				next = await sendSms(
					{ ...payload, idempotency_key: row.idempotency_key },
					textitKey,
					fetchImpl,
				);
				sent = next === "accepted";
			} catch {
				next = "queued";
			}
		}
		if (next !== row.status) {
			await query(UPDATE_STATUS, [next, row.id]);
		}
		results.push({ id: row.id, status: next, sent });
	}
	return results;
}
