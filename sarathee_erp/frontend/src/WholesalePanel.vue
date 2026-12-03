<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { Button, FormControl } from "frappe-ui";
import { api } from "./session";

const props = defineProps<{
  user: string;
  warehouse: string;
  warehouses: { name: string; warehouse_name: string }[];
}>();

const draftId = ref(localStorage.getItem(`sarathee-wholesale-current:${props.user || "signed-out"}`) || crypto.randomUUID());
localStorage.setItem(`sarathee-wholesale-current:${props.user || "signed-out"}`, draftId.value);
const step = ref(1);
const doc = ref({
  customer: "",
  terms: 30,
  size: "32",
  colour: "Indigo",
  qty: 6,
  fulfilment: "pickup",
  note: "",
});
function draftKey(part: "step" | "doc") {
  return `sarathee-wholesale:${props.user || "signed-out"}:${draftId.value}:${part}`;
}

onMounted(() => {
  const savedStep = localStorage.getItem(draftKey("step"));
  const savedDoc = localStorage.getItem(draftKey("doc"));
  if (savedStep) step.value = Number(JSON.parse(savedStep)) || 1;
  if (savedDoc) doc.value = JSON.parse(savedDoc);
});

watch([step, doc, draftId], () => {
  localStorage.setItem(draftKey("step"), JSON.stringify(step.value));
  localStorage.setItem(draftKey("doc"), JSON.stringify(doc.value));
}, { deep: true });

const busy = ref(false);
const error = ref("");
const preview = ref("");
const locationName = computed(
  () => props.warehouses.find((row) => row.name === props.warehouse)?.warehouse_name || "No location selected",
);
const steps = ["Branch and customer", "Scan or grid", "Stock, price, tax, credit", "Pickup or delivery", "Review and submit"];

async function saveStep() {
  busy.value = true;
  error.value = "";
  try {
    await api("sarathee_erp.api.save_wholesale_step", {
      idempotency_key: draftId.value,
      warehouse: props.warehouse,
      step: step.value,
      payload: doc.value,
    });
    if (step.value === 3) {
      preview.value = JSON.stringify(
        await api("sarathee_erp.api.preview_wholesale", {
          lines: [{ item_code: "JEANS", qty: Number(doc.value.qty), size: doc.value.size }],
          customer: doc.value.customer,
          tax_rate: 0,
        }),
        null,
        2,
      );
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Could not save this step";
  } finally {
    busy.value = false;
  }
}

function next() {
  saveStep();
  step.value = Math.min(5, step.value + 1);
}

function back() {
  step.value = Math.max(1, step.value - 1);
}

function newDocument() {
  draftId.value = crypto.randomUUID();
  localStorage.setItem(`sarathee-wholesale-current:${props.user || "signed-out"}`, draftId.value);
  step.value = 1;
  doc.value = { customer: "", terms: 30, size: "32", colour: "Indigo", qty: 6, fulfilment: "pickup", note: "" };
}
</script>

<template>
  <section class="rounded-lg border border-stone-200 bg-white p-6 shadow-sm">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold text-denim-deep">Wholesale order</h2>
        <p class="mt-1 text-sm text-stone-600">Step {{ step }} of 5. {{ steps[step - 1] }}</p>
      </div>
      <p class="rounded bg-denim-deep/5 px-3 py-2 text-sm">
        <span class="text-stone-500">Current location</span><br />
        <span class="font-medium">{{ locationName }}</span>
      </p>
    </div>
    <ol class="mt-4 flex flex-wrap gap-2 text-xs">
      <li v-for="(label, index) in steps" :key="label" class="rounded px-2 py-1" :class="step === index + 1 ? 'bg-denim text-paper' : 'bg-stone-100'">
        {{ index + 1 }}. {{ label }}
      </li>
    </ol>
    <div v-if="step === 1" class="mt-5 grid gap-4 sm:grid-cols-2">
      <FormControl v-model="doc.customer" label="Customer" type="text" />
      <FormControl v-model="doc.terms" label="Terms (days)" type="number" />
    </div>
    <div v-else-if="step === 2" class="mt-5 grid gap-4 sm:grid-cols-3">
      <FormControl v-model="doc.size" label="Size" type="text" />
      <FormControl v-model="doc.colour" label="Colour" type="text" />
      <FormControl v-model="doc.qty" label="Qty" type="number" />
    </div>
    <div v-else-if="step === 3" class="mt-5 text-sm text-stone-700">
      <p>Stock, price, tax, and credit are checked before anything is posted.</p>
      <pre v-if="preview" class="mt-3 overflow-auto rounded bg-stone-50 p-3 text-xs">{{ preview }}</pre>
    </div>
    <div v-else-if="step === 4" class="mt-5">
      <label class="block text-sm">
        <span class="mb-1.5 block font-medium">Fulfilment</span>
        <select v-model="doc.fulfilment" class="w-full rounded-md border border-stone-300 bg-white px-3 py-2">
          <option value="pickup">Pickup</option>
          <option value="delivery">Delivery</option>
        </select>
      </label>
    </div>
    <div v-else class="mt-5 text-sm">
      <p>{{ doc.customer || "No customer" }} · {{ doc.qty }} × size {{ doc.size }} / {{ doc.colour }}</p>
      <p>Terms {{ doc.terms }} days · {{ doc.fulfilment }} · {{ locationName }}</p>
    </div>
    <div class="mt-5 flex flex-wrap gap-2">
      <Button variant="subtle" type="button" :disabled="step === 1" @click="back">Back</Button>
      <Button v-if="step < 5" variant="solid" theme="gray" type="button" :loading="busy" @click="next">Save and continue</Button>
      <Button v-else variant="subtle" type="button" :loading="busy" @click="saveStep">Save draft</Button>
      <Button variant="subtle" type="button" @click="newDocument">New document</Button>
    </div>
    <p v-if="error" class="mt-3 text-sm text-red-800">{{ error }}</p>
  </section>
</template>
