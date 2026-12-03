<script setup lang="ts">
import { computed, ref } from "vue";
import { Button, FormControl } from "frappe-ui";
import { api } from "./session";
import { useDraft } from "./draft";

const props = defineProps<{
  user: string;
  warehouse: string;
  warehouses: { name: string; warehouse_name: string }[];
}>();

const basket = ref({
  barcode: "",
  item: "JEANS",
  qty: 1,
  rate: 2700,
  cash: 3000,
  card: 0,
  cardRef: "",
  note: "",
});
useDraft(`sarathee-pos-draft:${props.user || "signed-out"}`, basket);

const busy = ref(false);
const error = ref("");
const result = ref("");
const locationName = computed(
  () => props.warehouses.find((row) => row.name === props.warehouse)?.warehouse_name || "No location selected",
);
const due = computed(() => Number(basket.value.qty || 0) * Number(basket.value.rate || 0));
const change = computed(() => Math.max(0, Number(basket.value.cash || 0) + Number(basket.value.card || 0) - due.value));

async function scan() {
  busy.value = true;
  error.value = "";
  try {
    const found = await api<Record<string, unknown>>("sarathee_erp.api.lookup_barcode", {
      barcode: basket.value.barcode.trim(),
      warehouse: props.warehouse,
    });
    if (found.item_code) basket.value.item = String(found.item_code);
    result.value = JSON.stringify(found, null, 2);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Scan failed";
  } finally {
    busy.value = false;
  }
}

async function hold() {
  await post("sarathee_erp.api.hold_basket", {
    idempotency_key: crypto.randomUUID(),
    warehouse: props.warehouse,
    lines: lines(),
  });
}

async function checkout() {
  const tenders = [];
  if (Number(basket.value.cash)) tenders.push({ mode: "Cash", amount: Number(basket.value.cash) });
  if (Number(basket.value.card)) {
    tenders.push({ mode: "Card", amount: Number(basket.value.card), reference: basket.value.cardRef });
  }
  await post("sarathee_erp.api.pos_checkout", {
    idempotency_key: crypto.randomUUID(),
    warehouse: props.warehouse,
    lines: lines(),
    tenders,
  });
}

function lines() {
  return [{ item_code: basket.value.item, qty: Number(basket.value.qty), rate: Number(basket.value.rate) }];
}

async function post(method: string, args: Record<string, unknown>) {
  busy.value = true;
  error.value = "";
  try {
    result.value = JSON.stringify(await api(method, args), null, 2);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Sale failed";
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="rounded-lg border border-stone-200 bg-white p-6 shadow-sm">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold text-denim-deep">Retail till</h2>
        <p class="mt-1 text-sm text-stone-600">Scan a barcode, hold the basket, or take cash and card.</p>
      </div>
      <p class="rounded bg-denim-deep/5 px-3 py-2 text-sm">
        <span class="text-stone-500">Current location</span><br />
        <span class="font-medium">{{ locationName }}</span>
      </p>
    </div>
    <div class="mt-5 grid gap-4 sm:grid-cols-2">
      <FormControl v-model="basket.barcode" label="Barcode" type="text" />
      <FormControl v-model="basket.item" label="Item" type="text" />
      <FormControl v-model="basket.qty" label="Qty" type="number" />
      <FormControl v-model="basket.rate" label="Rate (LKR)" type="number" />
      <FormControl v-model="basket.cash" label="Cash tendered" type="number" />
      <FormControl v-model="basket.card" label="Card" type="number" />
      <FormControl v-model="basket.cardRef" label="Card reference" type="text" />
    </div>
    <p class="mt-4 text-sm">Due LKR {{ due.toFixed(2) }}. Change LKR {{ change.toFixed(2) }}.</p>
    <div class="mt-4 flex flex-wrap gap-2">
      <Button variant="subtle" type="button" :loading="busy" @click="scan">Find barcode</Button>
      <Button variant="subtle" type="button" :loading="busy" @click="hold">Hold basket</Button>
      <Button variant="solid" theme="gray" type="button" :loading="busy" @click="checkout">Take payment</Button>
    </div>
    <p v-if="error" class="mt-3 text-sm text-red-800">{{ error }}</p>
    <pre v-if="result" class="mt-4 overflow-auto rounded bg-stone-50 p-3 text-xs">{{ result }}</pre>
  </section>
</template>
