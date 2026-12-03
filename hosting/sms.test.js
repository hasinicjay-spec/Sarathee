import assert from "node:assert/strict";
import test from "node:test";

import { ReceiptError } from "./receipt.js";
import { FakeTextIt, createMemorySms, deliver, previewSms, queueMessage } from "./sms.js";

test("the message is stored on the document before the fake provider sends", async () => {
	const provider = new FakeTextIt();
	const books = createMemorySms(provider);
	const original = provider.send.bind(provider);
	provider.send = (payload, headers) => {
		assert.equal(books.inTransaction, false);
		return original(payload, headers);
	};
	const saved = await queueMessage(books, {
		referenceName: "LIVE-ORDER-1",
		event: "order_confirmation",
		phone: "0770000094",
		language: "en",
	}, {
		beforeCommit({ notice }) {
			assert.equal(notice.notification, "SMS-1");
			assert.equal(provider.sent.length, 0);
		},
	});
	assert.equal(saved.status, "accepted");
	assert.equal(saved.send_count, 1);
	assert.equal(saved.notification, "SMS-1");
	assert.equal(saved.document, "NOTICE-1");
	assert.equal(saved.provider_id, "msg-1");
	assert.equal(provider.sent.length, 1);
	assert.equal(provider.sent[0].headers["X-API-VERSION"], "v1");
	await assert.rejects(
		() => queueMessage(books, {
			referenceName: "ROLLED-BACK",
			event: "order_confirmation",
			phone: "0770000094",
			language: "en",
		}, {
			beforeCommit() {
				throw new ReceiptError("stop", 422);
			},
		}),
		(error) => error.status === 422,
	);
	assert.equal(provider.sent.length, 1);
	assert.equal(await books.getNotice("ROLLED-BACK", "order_confirmation"), null);
});

test("an ambiguous timeout is resolved before a second send", async () => {
	const provider = new FakeTextIt();
	provider.timeoutOnce = true;
	const books = createMemorySms(provider);
	const first = await queueMessage(books, {
		referenceName: "TIMEOUT-1",
		event: "order_confirmation",
		phone: "+94 77 000 0094",
		language: "en",
	});
	assert.equal(first.status, "ambiguous");
	assert.equal(first.provider_id, "");
	assert.equal(provider.sent.length, 1);
	assert.equal(first.send_count, 1);
	const second = await deliver(books, first.name);
	assert.equal(second.status, "accepted");
	assert.equal(second.provider_id, "msg-1");
	assert.equal(second.delivered, 0);
	assert.equal(provider.sent.length, 1);
	assert.equal(second.send_count, 1);
});

test("an opt-out blocks the send", async () => {
	const provider = new FakeTextIt();
	const books = createMemorySms(provider);
	await books.setPreference({ customer: "Quiet Buyer", phone: "0771111111", language: "en", optedOut: true });
	const saved = await queueMessage(books, {
		referenceName: "QUIET-1",
		event: "order_confirmation",
		phone: "0771111111",
		language: "en",
		customer: "Quiet Buyer",
	});
	assert.equal(saved.status, "opted_out");
	assert.equal(saved.send_count, 0);
	assert.equal(saved.notification, "SMS-1");
	assert.equal(provider.sent.length, 0);
});

test("a signed-in user previews an order confirmation once", async () => {
	const provider = new FakeTextIt();
	const books = createMemorySms(provider);
	await assert.rejects(
		() => previewSms(books, null, { event: "order_confirmation", language: "si", name: "LIVE-ORDER-1" }),
		(error) => error.status === 401,
	);
	const viewed = await previewSms(books, { email: "cashier@sarathee.local" }, {
		event: "order_confirmation",
		language: "si",
		name: "LIVE-ORDER-1",
		phone: "0770000094",
	});
	assert.match(viewed.preview, /සරතී/);
	assert.equal(viewed.status, "accepted");
	assert.equal(viewed.send_count, 1);
	const again = await previewSms(books, { email: "cashier@sarathee.local" }, {
		event: "order_confirmation",
		language: "si",
		name: "LIVE-ORDER-1",
		phone: "0770000094",
	});
	assert.equal(again.duplicate, true);
	assert.equal(again.status, "accepted");
	assert.equal(again.send_count, 1);
	assert.equal(provider.sent.length, 1);
});
