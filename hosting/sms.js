import { ReceiptError } from "./receipt.js";

export const TEMPLATES = {
	order_confirmation: {
		en: "Sarathee Denim: order {name} is confirmed.",
		si: "සරතී ඩෙනිම්: ඇණවුම {name} තහවුරුයි.",
	},
	pickup: {
		en: "Sarathee Denim: order {name} is ready for pickup.",
		si: "සරතී ඩෙනිම්: ඇණවුම {name} ලබා ගැනීමට සූදානම්.",
	},
	dispatch: {
		en: "Sarathee Denim: order {name} is on the way. Waybill {waybill}.",
		si: "සරතී ඩෙනිම්: ඇණවුම {name} යවා ඇත. Waybill {waybill}.",
	},
	payment_reminder: {
		en: "Sarathee Denim: invoice {name} still has a balance.",
		si: "සරතී ඩෙනිම්: ඉන්වොයිසිය {name} හි ශේෂයක් ඇත.",
	},
};

const SCHEMA = [
	`CREATE TABLE IF NOT EXISTS sarathee_notice (
	  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
	  reference_name VARCHAR(191) NOT NULL,
	  event_name VARCHAR(64) NOT NULL,
	  notification VARCHAR(191) NULL,
	  PRIMARY KEY (id),
	  UNIQUE KEY uq_sarathee_notice (reference_name, event_name)
	) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`,
	`CREATE TABLE IF NOT EXISTS sarathee_sms_message (
	  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
	  idempotency_key VARCHAR(191) NOT NULL,
	  reference_name VARCHAR(191) NOT NULL,
	  event_name VARCHAR(64) NOT NULL,
	  phone VARCHAR(32) NOT NULL,
	  language_code VARCHAR(8) NOT NULL,
	  body TEXT NOT NULL,
	  status VARCHAR(32) NOT NULL,
	  provider_id VARCHAR(64) NOT NULL DEFAULT '',
	  delivered TINYINT NOT NULL DEFAULT 0,
	  PRIMARY KEY (id),
	  UNIQUE KEY uq_sarathee_sms_message (idempotency_key)
	) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`,
	`CREATE TABLE IF NOT EXISTS sarathee_sms_preference (
	  customer VARCHAR(191) NOT NULL,
	  phone VARCHAR(32) NOT NULL,
	  language_code VARCHAR(8) NOT NULL,
	  opted_out TINYINT NOT NULL DEFAULT 0,
	  PRIMARY KEY (customer)
	) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`,
	`CREATE TABLE IF NOT EXISTS sarathee_sms_send (
	  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
	  idempotency_key VARCHAR(191) NOT NULL,
	  provider_id VARCHAR(64) NOT NULL,
	  PRIMARY KEY (id),
	  UNIQUE KEY uq_sarathee_sms_send (idempotency_key)
	) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`,
];

export class AmbiguousTimeout extends Error {
	constructor() {
		super("The provider may have accepted the message.");
		this.name = "AmbiguousTimeout";
	}
}

export class FakeTextIt {
	constructor() {
		this.sent = [];
		this.accepted = new Map();
		this.timeoutOnce = false;
	}

	send(payload, headers) {
		const key = headers["Idempotency-Key"];
		this.sent.push({ payload, headers });
		const providerId = `msg-${this.sent.length}`;
		this.accepted.set(key, providerId);
		if (this.timeoutOnce) {
			this.timeoutOnce = false;
			throw new AmbiguousTimeout();
		}
		return { status: "accepted", id: providerId };
	}

	find(idempotencyKey) {
		return this.accepted.get(idempotencyKey) || null;
	}
}

export function normalizePhone(value) {
	let digits = String(value || "").replace(/\D/g, "");
	if (digits.startsWith("00")) digits = digits.slice(2);
	if (digits.startsWith("0")) digits = `94${digits.slice(1)}`;
	if (digits.length === 9) digits = `94${digits}`;
	if (!(digits.startsWith("94") && digits.length === 11)) {
		throw new ReceiptError("Enter a Sri Lankan mobile number.", 422);
	}
	return digits;
}

export function render(event, language, name, waybill = "") {
	const languages = TEMPLATES[event] || {};
	const template = languages[language] || languages.en;
	if (!template) throw new ReceiptError(`Unknown message ${event}.`, 422);
	return template.replaceAll("{name}", name).replaceAll("{waybill}", waybill || "");
}

export async function previewSms(books, actor, input) {
	if (!actor) throw new ReceiptError("Sign in to preview a message.", 401);
	const event = String(input.event || "order_confirmation");
	const language = String(input.language || "en");
	const name = String(input.name || "").trim();
	if (!name) throw new ReceiptError("Name the order.", 422);
	const preview = render(event, language, name, input.waybill || "");
	if (event !== "order_confirmation") return { preview };
	const stored = await queueMessage(books, {
		referenceName: name,
		event,
		phone: input.phone || "0770000094",
		language,
		customer: String(input.customer || ""),
		waybill: input.waybill || "",
	});
	return { ...stored, preview };
}

export async function queueMessage(books, input, hooks = {}) {
	const recorded = await books.transaction(async (tx) => {
		const key = `Notice:${input.referenceName}:${input.event}`;
		const existing = await tx.getMessageByKey(key);
		if (existing) {
			const notice = await tx.getNotice(input.referenceName, input.event);
			return {
				message: existing,
				notice,
				send: existing.status === "queued" || existing.status === "ambiguous",
				duplicate: true,
			};
		}
		const pref = input.customer ? await tx.preference(input.customer) : null;
		const optedOut = Boolean(pref && pref.opted_out);
		const language = (pref && pref.language) || input.language || "en";
		const body = render(input.event, language, input.referenceName, input.waybill || "");
		const phone = input.phone && !optedOut ? normalizePhone(input.phone) : String(input.phone || "");
		const notice = await tx.insertNotice(input.referenceName, input.event);
		const message = await tx.insertMessage({
			key,
			referenceName: input.referenceName,
			event: input.event,
			phone,
			language,
			body,
			status: optedOut ? "opted_out" : "queued",
		});
		await tx.attach(notice.id, message.name);
		if (hooks.beforeCommit) await hooks.beforeCommit({ message, notice });
		return { message, notice, send: message.status === "queued", duplicate: false };
	});
	if (!recorded.send) return present(books, recorded.message, recorded.duplicate);
	return deliver(books, recorded.message.name);
}

export async function deliver(books, messageName) {
	const doc = await books.getMessage(messageName);
	if (!doc) throw new ReceiptError("That message is not stored.", 404);
	if (doc.status === "accepted" || doc.status === "opted_out") return present(books, doc, true);
	if (doc.status === "ambiguous") {
		const found = await books.provider.find(doc.idempotency_key);
		if (found) return present(books, await books.markAccepted(doc.id, found), false);
	}
	try {
		const response = await books.provider.send(
			{ to: doc.phone, text: doc.body },
			{
				"Content-Type": "application/json",
				"X-API-VERSION": "v1",
				"Idempotency-Key": doc.idempotency_key,
			},
		);
		return present(books, await books.markAccepted(doc.id, response.id), false);
	} catch (error) {
		if (error instanceof AmbiguousTimeout || error?.name === "AmbiguousTimeout") {
			return present(books, await books.markAmbiguous(doc.id), false);
		}
		throw error;
	}
}

async function present(books, message, duplicate) {
	const notice = await books.getNotice(message.reference_name, message.event);
	return {
		duplicate,
		name: message.name,
		status: message.status,
		provider_id: message.provider_id || "",
		delivered: Number(message.delivered || 0),
		body: message.body,
		phone: message.phone,
		preview: message.body,
		send_count: await books.sendCount(message.idempotency_key),
		document: notice ? notice.name : "",
		notification: notice ? notice.notification : "",
	};
}

function mapMessage(row) {
	if (!row) return null;
	return {
		id: Number(row.id),
		name: `SMS-${row.id}`,
		idempotency_key: row.idempotency_key,
		reference_name: row.reference_name,
		event: row.event_name,
		phone: row.phone,
		language: row.language_code,
		body: row.body,
		status: row.status,
		provider_id: row.provider_id || "",
		delivered: Number(row.delivered || 0),
	};
}

function mapNotice(row) {
	if (!row) return null;
	return {
		id: Number(row.id),
		name: `NOTICE-${row.id}`,
		reference_name: row.reference_name,
		event: row.event_name,
		notification: row.notification || "",
	};
}

export function createMemorySms(provider = new FakeTextIt()) {
	const messages = [];
	const notices = [];
	const preferences = [];
	let nextMessage = 1;
	let nextNotice = 1;
	const books = {
		provider,
		inTransaction: false,
		async ensure() {},
		async sendCount(key) {
			return provider.sent.filter((row) => row.headers["Idempotency-Key"] === key).length;
		},
		async getMessage(name) {
			return messages.find((row) => row.name === name) || null;
		},
		async getNotice(reference, event) {
			return notices.find((row) => row.reference_name === reference && row.event === event) || null;
		},
		async markAccepted(id, providerId) {
			const row = messages.find((item) => item.id === id);
			row.status = "accepted";
			row.provider_id = providerId;
			row.delivered = 0;
			return { ...row };
		},
		async markAmbiguous(id) {
			const row = messages.find((item) => item.id === id);
			row.status = "ambiguous";
			row.provider_id = "";
			return { ...row };
		},
		async setPreference({ customer, phone, language = "en", optedOut = false }) {
			const row = { customer, phone: normalizePhone(phone), language, opted_out: Boolean(optedOut) };
			const existing = preferences.find((item) => item.customer === customer);
			if (existing) Object.assign(existing, row);
			else preferences.push(row);
			return row;
		},
		transaction(fn) {
			const saved = structuredClone({ messages, notices, preferences, nextMessage, nextNotice });
			books.inTransaction = true;
			return Promise.resolve()
				.then(() => fn(memoryTx()))
				.then((value) => {
					books.inTransaction = false;
					return value;
				})
				.catch((error) => {
					messages.splice(0, messages.length, ...saved.messages);
					notices.splice(0, notices.length, ...saved.notices);
					preferences.splice(0, preferences.length, ...saved.preferences);
					nextMessage = saved.nextMessage;
					nextNotice = saved.nextNotice;
					books.inTransaction = false;
					throw error;
				});
		},
	};

	function memoryTx() {
		return {
			async getMessageByKey(key) {
				return messages.find((row) => row.idempotency_key === key) || null;
			},
			async preference(customer) {
				return preferences.find((row) => row.customer === customer) || null;
			},
			async getNotice(reference, event) {
				return notices.find((row) => row.reference_name === reference && row.event === event) || null;
			},
			async insertNotice(reference, event) {
				const existing = notices.find((row) => row.reference_name === reference && row.event === event);
				if (existing) return existing;
				const row = { id: nextNotice, name: `NOTICE-${nextNotice}`, reference_name: reference, event, notification: "" };
				nextNotice += 1;
				notices.push(row);
				return row;
			},
			async insertMessage(input) {
				const row = {
					id: nextMessage,
					name: `SMS-${nextMessage}`,
					idempotency_key: input.key,
					reference_name: input.referenceName,
					event: input.event,
					phone: input.phone,
					language: input.language,
					body: input.body,
					status: input.status,
					provider_id: "",
					delivered: 0,
				};
				nextMessage += 1;
				messages.push(row);
				return row;
			},
			async attach(noticeId, messageName) {
				notices.find((row) => row.id === noticeId).notification = messageName;
			},
		};
	}

	return books;
}

export function createMysqlSms(pool) {
	async function query(sql, params = []) {
		const [rows] = await pool.query(sql, params);
		return rows;
	}
	const provider = {
		async send(_payload, headers) {
			const key = headers["Idempotency-Key"];
			const existing = await query("SELECT provider_id FROM sarathee_sms_send WHERE idempotency_key = ?", [key]);
			if (existing.length) return { status: "accepted", id: existing[0].provider_id };
			const counted = await query("SELECT COUNT(*) AS n FROM sarathee_sms_send");
			const providerId = `msg-${Number(counted[0].n) + 1}`;
			try {
				await query("INSERT INTO sarathee_sms_send (idempotency_key, provider_id) VALUES (?, ?)", [key, providerId]);
			} catch (error) {
				if (!error || error.code !== "ER_DUP_ENTRY") throw error;
				const again = await query("SELECT provider_id FROM sarathee_sms_send WHERE idempotency_key = ?", [key]);
				return { status: "accepted", id: again[0].provider_id };
			}
			return { status: "accepted", id: providerId };
		},
		async find(key) {
			const rows = await query("SELECT provider_id FROM sarathee_sms_send WHERE idempotency_key = ?", [key]);
			return rows.length ? rows[0].provider_id : null;
		},
	};
	return {
		provider,
		inTransaction: false,
		async ensure() {
			for (const statement of SCHEMA) await query(statement);
		},
		async sendCount(key) {
			const rows = await query("SELECT COUNT(*) AS n FROM sarathee_sms_send WHERE idempotency_key = ?", [key]);
			return Number(rows[0].n);
		},
		async getMessage(name) {
			const id = Number(String(name).replace("SMS-", ""));
			const rows = await query("SELECT * FROM sarathee_sms_message WHERE id = ?", [id]);
			return mapMessage(rows[0]);
		},
		async getNotice(reference, event) {
			const rows = await query(
				"SELECT * FROM sarathee_notice WHERE reference_name = ? AND event_name = ?",
				[reference, event],
			);
			return mapNotice(rows[0]);
		},
		async markAccepted(id, providerId) {
			await query(
				"UPDATE sarathee_sms_message SET status = 'accepted', provider_id = ?, delivered = 0 WHERE id = ?",
				[providerId, id],
			);
			const rows = await query("SELECT * FROM sarathee_sms_message WHERE id = ?", [id]);
			return mapMessage(rows[0]);
		},
		async markAmbiguous(id) {
			await query("UPDATE sarathee_sms_message SET status = 'ambiguous', provider_id = '' WHERE id = ?", [id]);
			const rows = await query("SELECT * FROM sarathee_sms_message WHERE id = ?", [id]);
			return mapMessage(rows[0]);
		},
		transaction(fn) {
			return pool.getConnection().then(async (connection) => {
				const txQuery = async (sql, params = []) => {
					const [rows] = await connection.query(sql, params);
					return rows;
				};
				try {
					await connection.beginTransaction();
					const result = await fn(mysqlTx(txQuery));
					await connection.commit();
					return result;
				} catch (error) {
					await connection.rollback();
					throw error;
				} finally {
					connection.release();
				}
			});
		},
	};
}

function mysqlTx(query) {
	return {
		async getMessageByKey(key) {
			const rows = await query("SELECT * FROM sarathee_sms_message WHERE idempotency_key = ?", [key]);
			return mapMessage(rows[0]);
		},
		async preference(customer) {
			const rows = await query("SELECT * FROM sarathee_sms_preference WHERE customer = ?", [customer]);
			if (!rows.length) return null;
			return { customer: rows[0].customer, phone: rows[0].phone, language: rows[0].language_code, opted_out: Boolean(rows[0].opted_out) };
		},
		async getNotice(reference, event) {
			const rows = await query(
				"SELECT * FROM sarathee_notice WHERE reference_name = ? AND event_name = ?",
				[reference, event],
			);
			return mapNotice(rows[0]);
		},
		async insertNotice(reference, event) {
			const existing = await this.getNotice(reference, event);
			if (existing) return existing;
			const inserted = await query(
				"INSERT INTO sarathee_notice (reference_name, event_name, notification) VALUES (?, ?, '')",
				[reference, event],
			);
			return { id: Number(inserted.insertId), name: `NOTICE-${inserted.insertId}`, reference_name: reference, event, notification: "" };
		},
		async insertMessage(input) {
			const inserted = await query(
				`INSERT INTO sarathee_sms_message
				 (idempotency_key, reference_name, event_name, phone, language_code, body, status)
				 VALUES (?, ?, ?, ?, ?, ?, ?)`,
				[input.key, input.referenceName, input.event, input.phone, input.language, input.body, input.status],
			);
			const id = Number(inserted.insertId);
			return {
				id,
				name: `SMS-${id}`,
				idempotency_key: input.key,
				reference_name: input.referenceName,
				event: input.event,
				phone: input.phone,
				language: input.language,
				body: input.body,
				status: input.status,
				provider_id: "",
				delivered: 0,
			};
		},
		async attach(noticeId, messageName) {
			await query("UPDATE sarathee_notice SET notification = ? WHERE id = ?", [messageName, noticeId]);
		},
	};
}
