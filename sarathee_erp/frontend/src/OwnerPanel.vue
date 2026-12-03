<script setup lang="ts">
import { computed, ref } from "vue";
import { Button } from "frappe-ui";
import { api } from "./session";

const props = defineProps<{
  warehouse: string;
  warehouses: { name: string; warehouse_name: string }[];
}>();

const busy = ref(false);
const error = ref("");
const report = ref("");
const locationName = computed(
  () => props.warehouses.find((row) => row.name === props.warehouse)?.warehouse_name || "No location selected",
);

async function load() {
  busy.value = true;
  error.value = "";
  try {
    report.value = JSON.stringify(await api("sarathee_erp.api.owner_screen"), null, 2);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "The owner screen is not available for this login";
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="rounded-lg border border-stone-200 bg-white p-6 shadow-sm">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold text-denim-deep">Owner</h2>
        <p class="mt-1 text-sm text-stone-600">Sales, cash, debtors, reorder, and open work, from posted documents.</p>
      </div>
      <p class="rounded bg-denim-deep/5 px-3 py-2 text-sm">
        <span class="text-stone-500">Current location</span><br />
        <span class="font-medium">{{ locationName }}</span>
      </p>
    </div>
    <Button class="mt-4" variant="solid" theme="gray" type="button" :loading="busy" @click="load">Show the books</Button>
    <p v-if="error" class="mt-3 text-sm text-red-800">{{ error }}</p>
    <pre v-if="report" class="mt-4 overflow-auto rounded bg-stone-50 p-3 text-xs">{{ report }}</pre>
  </section>
</template>
