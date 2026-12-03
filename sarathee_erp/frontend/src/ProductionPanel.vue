<script setup lang="ts">
import { computed, ref } from "vue";
import { Button, FormControl } from "frappe-ui";
import { api } from "./session";
import { useDraft } from "./draft";

const props = defineProps<{
  user: string;
  warehouse: string;
  warehouses: { name: string; warehouse_name: string }[];
  canManufacture: boolean;
  canOperate: boolean;
}>();

const draft = ref({
  style: "Classic Jean",
  lines: [
    { size: "32", colour: "Indigo", qty: 10 },
    { size: "34", colour: "Indigo", qty: 10 },
  ],
  rolls: [
    { roll_id: "", dye_lot: "", qty: 30 },
    { roll_id: "", dye_lot: "", qty: 10 },
  ],
  operations: ["Cutting", "Sewing", "Washing", "Finishing", "Inspection", "Packing"],
});
useDraft(`sarathee-production-draft:${props.user || "signed-out"}`, draft);

const busy = ref(false);
const error = ref("");
const preview = ref("");
const result = ref("");
const cards = ref("");

const locationName = computed(
  () => props.warehouses.find((row) => row.name === props.warehouse)?.warehouse_name || "No location selected",
);
const qty = computed(() => draft.value.lines.reduce((sum, row) => sum + Number(row.qty || 0), 0));
const yards = computed(() => qty.value * 2);
const supplied = computed(() => draft.value.rolls.reduce((sum, row) => sum + Number(row.qty || 0), 0));
const material = computed(() => supplied.value * 660);
const conversion = 6000;
const finished = computed(() => material.value + conversion);
const unit = computed(() => (qty.value ? finished.value / qty.value : 0));

function money(value: number) {
  return new Intl.NumberFormat("en-LK", { style: "currency", currency: "LKR", maximumFractionDigits: 2 }).format(
    value || 0,
  );
}

async function showPreview() {
  busy.value = true;
  error.value = "";
  try {
    const found = await api<Record<string, unknown>>("sarathee_erp.api.cost_preview", {
      qty: qty.value,
      rolls: draft.value.rolls,
    });
    preview.value = JSON.stringify(found, null, 2);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Preview failed";
  } finally {
    busy.value = false;
  }
}

async function release() {
  busy.value = true;
  error.value = "";
  try {
    const posted = await api<Record<string, unknown>>("sarathee_erp.api.release_production", {
      idempotency_key: crypto.randomUUID(),
      warehouse: props.warehouse,
      rolls: draft.value.rolls,
      qty: qty.value,
      style: draft.value.style,
      size_ratio: sizeRatio(),
      colours: colourRatio(),
      labour_source_id: "LAB-001",
    });
    result.value = JSON.stringify(posted, null, 2);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Release failed";
  } finally {
    busy.value = false;
  }
}

async function loadCards() {
  busy.value = true;
  error.value = "";
  try {
    const rows = await api<unknown[]>("sarathee_erp.api.my_job_cards");
    cards.value = JSON.stringify(rows, null, 2);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Could not load job cards";
  } finally {
    busy.value = false;
  }
}

function sizeRatio() {
  const total = qty.value || 1;
  const shares: Record<string, number> = {};
  for (const row of draft.value.lines) {
    shares[row.size] = (shares[row.size] || 0) + Number(row.qty || 0) / total;
  }
  return shares;
}

function colourRatio() {
  const total = qty.value || 1;
  const shares: Record<string, number> = {};
  for (const row of draft.value.lines) {
    shares[row.colour] = (shares[row.colour] || 0) + Number(row.qty || 0) / total;
  }
  return shares;
}
</script>

<template>
  <section class="rounded-lg border border-stone-200 bg-white p-6 shadow-sm">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold text-denim-deep">Production</h2>
        <p class="mt-1 text-sm text-stone-600">Style, sizes, rolls, and the factory route. Release posts one work order.</p>
      </div>
      <p class="rounded bg-denim-deep/5 px-3 py-2 text-sm">
        <span class="text-stone-500">Current location</span><br />
        <span class="font-medium">{{ locationName }}</span>
      </p>
    </div>

    <div class="mt-5 grid gap-4 sm:grid-cols-2">
      <FormControl v-model="draft.style" label="Style" type="text" />
      <p class="self-end text-sm text-stone-700">{{ qty }} pieces · {{ yards }} yards of fabric</p>
    </div>

    <div class="mt-4 space-y-3">
      <div v-for="(row, index) in draft.lines" :key="index" class="grid gap-3 sm:grid-cols-3">
        <FormControl v-model="row.size" label="Size" type="text" />
        <FormControl v-model="row.colour" label="Colour" type="text" />
        <FormControl v-model="row.qty" label="Qty" type="number" />
      </div>
    </div>

    <h3 class="mt-6 text-sm font-semibold text-denim-deep">Rolls and shade lots</h3>
    <p class="text-sm" :class="supplied === yards ? 'text-stone-700' : 'text-red-800'">
      Material check: {{ supplied }} yards selected, {{ yards }} yards required.
    </p>
    <div class="mt-3 space-y-3">
      <div v-for="(row, index) in draft.rolls" :key="index" class="grid gap-3 sm:grid-cols-3">
        <FormControl v-model="row.roll_id" label="Roll" type="text" />
        <FormControl v-model="row.dye_lot" label="Shade lot" type="text" />
        <FormControl v-model="row.qty" label="Yards" type="number" />
      </div>
    </div>

    <h3 class="mt-6 text-sm font-semibold text-denim-deep">Operation schedule</h3>
    <ol class="mt-2 list-decimal space-y-1 pl-5 text-sm text-stone-700">
      <li v-for="step in draft.operations" :key="step">{{ step }}</li>
    </ol>

    <div class="mt-6 rounded border border-stone-200 px-3 py-3 text-sm">
      <p>Material {{ money(material) }}</p>
      <p>Conversion {{ money(conversion) }} (labour 2,000, piece rate 1,000, subcontract 2,000, overhead 1,000)</p>
      <p class="font-medium">Finished value {{ money(finished) }} · {{ money(unit) }} each</p>
    </div>

    <div class="mt-4 flex flex-wrap gap-2">
      <Button variant="subtle" type="button" :loading="busy" @click="showPreview">Cost preview</Button>
      <Button variant="solid" theme="gray" type="button" :loading="busy" :disabled="!canManufacture" @click="release">
        Release
      </Button>
      <Button v-if="canOperate || canManufacture" variant="subtle" type="button" :loading="busy" @click="loadCards">
        My job cards
      </Button>
    </div>
    <p v-if="!canManufacture" class="mt-2 text-sm text-stone-600">This login can see the plan. Only a production supervisor can release.</p>
    <p v-if="error" class="mt-3 text-sm text-red-800">{{ error }}</p>
    <pre v-if="preview" class="mt-4 overflow-auto rounded bg-stone-50 p-3 text-xs">{{ preview }}</pre>
    <pre v-if="result" class="mt-4 overflow-auto rounded bg-stone-50 p-3 text-xs">{{ result }}</pre>
    <pre v-if="cards" class="mt-4 overflow-auto rounded bg-stone-50 p-3 text-xs">{{ cards }}</pre>
  </section>
</template>
