<script setup lang="ts">
import { computed, ref } from "vue";
import { Button, FormControl } from "frappe-ui";
import { api } from "./session";
import { useDraft } from "./draft";

const props = defineProps<{
  screen: "lookup" | "transfer" | "purchase";
  user: string;
  warehouse: string;
  warehouses: { name: string; warehouse_name: string }[];
}>();

const lookup = ref({ barcode: "", message: "" });
const transfer = ref({
  step: "edit" as "edit" | "review" | "receive",
  source: "",
  destination: "",
  batch: "",
  qty: 20,
  transferName: "",
  receiveQty: 15,
  reason: "Partial receipt",
  note: "",
});
const purchase = ref({
  supplier: "Sample Denim Mill",
  item: "DENIM-FABRIC",
  qty: 10,
  rate: 1000,
  receiveQty: 4,
  note: "",
});
const draftUser = props.user || "signed-out";
useDraft(`sarathee-lookup-draft:${draftUser}`, lookup);
useDraft(`sarathee-transfer-draft:${draftUser}`, transfer);
useDraft(`sarathee-purchase-draft:${draftUser}`, purchase);

const busy = ref(false);
const error = ref("");
const cameraNote = ref("");
const result = ref("");

const locationName = computed(
  () => props.warehouses.find((row) => row.name === props.warehouse)?.warehouse_name || "No location selected",
);

async function findBarcode() {
  busy.value = true;
  error.value = "";
  try {
    const found = await api<Record<string, unknown>>("sarathee_erp.api.lookup_barcode", {
      barcode: lookup.value.barcode.trim(),
      warehouse: props.warehouse || undefined,
    });
    result.value = JSON.stringify(found, null, 2);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Lookup failed";
  } finally {
    busy.value = false;
  }
}

async function useCamera() {
  const Detector = (window as unknown as { BarcodeDetector?: new (opts: { formats: string[] }) => { detect: (source: CanvasImageSource) => Promise<{ rawValue: string }[]> } }).BarcodeDetector;
  if (!Detector || !navigator.mediaDevices?.getUserMedia) {
    cameraNote.value = "This browser has no BarcodeDetector. Type the code or use a keyboard wedge.";
    return;
  }
  const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
  const video = document.createElement("video");
  video.srcObject = stream;
  await video.play();
  const detector = new Detector({ formats: ["code_128", "ean_13", "qr_code"] });
  const hits = await detector.detect(video);
  stream.getTracks().forEach((track) => track.stop());
  if (hits[0]?.rawValue) {
    lookup.value.barcode = hits[0].rawValue;
    cameraNote.value = "";
    await findBarcode();
  } else {
    cameraNote.value = "No code in frame. Enter it manually.";
  }
}

async function dispatch() {
  busy.value = true;
  error.value = "";
  try {
    const posted = await api<{ name: string; in_transit: number }>("sarathee_erp.api.dispatch_transfer", {
      idempotency_key: crypto.randomUUID(),
      source: transfer.value.source || props.warehouse,
      destination: transfer.value.destination,
      lines: [{ item_code: "DENIM-FABRIC", batch_no: transfer.value.batch, qty: Number(transfer.value.qty), uom: "Yard" }],
    });
    transfer.value.transferName = posted.name;
    transfer.value.step = "receive";
    transfer.value.note = `Dispatched. In transit: ${posted.in_transit}`;
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Dispatch failed";
  } finally {
    busy.value = false;
  }
}

async function receiveSome() {
  busy.value = true;
  error.value = "";
  try {
    const posted = await api<{ status: string; in_transit: number }>("sarathee_erp.api.receive_transfer", {
      transfer: transfer.value.transferName,
      idempotency_key: crypto.randomUUID(),
      qty: Number(transfer.value.receiveQty),
      difference_reason: transfer.value.reason,
    });
    transfer.value.note = `${posted.status}. Still in transit: ${posted.in_transit}`;
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Receipt failed";
  } finally {
    busy.value = false;
  }
}

async function buy() {
  busy.value = true;
  error.value = "";
  try {
    const posted = await api<Record<string, unknown>>("sarathee_erp.api.create_local_purchase", {
      idempotency_key: crypto.randomUUID(),
      supplier: purchase.value.supplier,
      warehouse: props.warehouse,
      item_code: purchase.value.item,
      qty: Number(purchase.value.qty),
      rate: Number(purchase.value.rate),
      receive_qty: Number(purchase.value.receiveQty),
    });
    result.value = JSON.stringify(posted, null, 2);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Purchase failed";
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="rounded-lg border border-stone-200 bg-white p-6 shadow-sm">
    <p class="text-sm text-stone-600">Current location: {{ locationName }}</p>

    <form v-if="screen === 'lookup'" class="mt-4 space-y-4" @submit.prevent="findBarcode">
      <h2 class="text-lg font-semibold text-denim-deep">Barcode lookup</h2>
      <p class="text-sm text-stone-600">A USB or Bluetooth wedge types the code and presses Enter. You can also type it.</p>
      <FormControl v-model="lookup.barcode" label="Barcode" type="text" required />
      <div class="flex gap-2">
        <Button variant="solid" theme="gray" :loading="busy" type="submit">Look up</Button>
        <Button variant="subtle" type="button" @click="useCamera">Camera</Button>
      </div>
      <p v-if="cameraNote" class="text-sm text-stone-700">{{ cameraNote }}</p>
    </form>

    <div v-else-if="screen === 'transfer'" class="mt-4 space-y-4">
      <h2 class="text-lg font-semibold text-denim-deep">Transfer</h2>
      <p class="text-sm text-stone-600">Stock stays in transit until the destination posts the receipt.</p>
      <template v-if="transfer.step === 'edit' || transfer.step === 'review'">
        <label class="block text-sm">
          <span class="mb-1.5 block font-medium">Source</span>
          <select v-model="transfer.source" class="w-full rounded-md border border-stone-300 bg-white px-3 py-2">
            <option v-for="row in warehouses" :key="row.name" :value="row.name">{{ row.warehouse_name }}</option>
          </select>
        </label>
        <FormControl v-model="transfer.destination" label="Destination warehouse" type="text" />
        <FormControl v-model="transfer.batch" label="Roll or batch" type="text" />
        <FormControl v-model="transfer.qty" label="Yards" type="number" />
        <Button v-if="transfer.step === 'edit'" variant="subtle" type="button" @click="transfer.step = 'review'">Review</Button>
        <div v-else class="rounded border border-stone-200 p-3 text-sm">
          <p>{{ transfer.qty }} yards of {{ transfer.batch || "the item" }}</p>
          <p>From {{ transfer.source || warehouse }} to {{ transfer.destination }}</p>
          <div class="mt-3 flex gap-2">
            <Button variant="subtle" type="button" @click="transfer.step = 'edit'">Back</Button>
            <Button variant="solid" theme="gray" :loading="busy" type="button" @click="dispatch">Dispatch</Button>
          </div>
        </div>
      </template>
      <template v-else>
        <p class="text-sm">{{ transfer.note }}</p>
        <FormControl v-model="transfer.receiveQty" label="Receive yards" type="number" />
        <FormControl v-model="transfer.reason" label="Difference reason" type="text" />
        <Button variant="solid" theme="gray" :loading="busy" type="button" @click="receiveSome">Post receipt</Button>
      </template>
    </div>

    <form v-else class="mt-4 space-y-4" @submit.prevent="buy">
      <h2 class="text-lg font-semibold text-denim-deep">Local purchase receipt</h2>
      <p class="text-sm text-stone-600">Requisition, order, partial receipt, inspection, and supplier invoice in LKR.</p>
      <FormControl v-model="purchase.supplier" label="Supplier" type="text" required />
      <FormControl v-model="purchase.item" label="Item" type="text" required />
      <FormControl v-model="purchase.qty" label="Order quantity" type="number" required />
      <FormControl v-model="purchase.receiveQty" label="Receive now" type="number" required />
      <FormControl v-model="purchase.rate" label="Rate (LKR)" type="number" required />
      <Button variant="solid" theme="gray" :loading="busy" type="submit">Post receipt</Button>
    </form>

    <p v-if="error" class="mt-3 text-sm text-red-800">{{ error }}</p>
    <pre v-if="result" class="mt-4 overflow-auto rounded bg-paper p-3 text-xs text-ink">{{ result }}</pre>
  </section>
</template>
