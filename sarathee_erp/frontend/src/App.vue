<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { Button, FormControl } from "frappe-ui";
import OwnerPanel from "./OwnerPanel.vue";
import Phase2Panels from "./Phase2Panels.vue";
import PosPanel from "./PosPanel.vue";
import ProductionPanel from "./ProductionPanel.vue";
import WholesalePanel from "./WholesalePanel.vue";
import {
  api,
  signIn,
  signOut,
  type ReceiptResult,
  type SessionContext,
} from "./session";
import { useDraft } from "./draft";

const session = ref<SessionContext | null>(null);
const loading = ref(true);
const busy = ref(false);
const error = ref("");
const email = ref("clerk@sarathee.local");
const password = ref("");
const supplier = ref("");
const warehouse = ref("");
const rate = ref(2);
const exchange = ref(300);
const freight = ref(6000);
const rolls = ref([
  { roll_id: "", length_yards: 60 },
  { roll_id: "", length_yards: 40 },
]);
const idempotencyKey = ref(crypto.randomUUID());
const result = ref<ReceiptResult | null>(null);
const screen = ref<"receive" | "lookup" | "transfer" | "purchase" | "production" | "pos" | "wholesale" | "owner">("receive");
useDraft("sarathee-receive-draft", rolls);
useDraft("sarathee-screen", screen);

const screens = computed(() => {
  const base = ["receive", "lookup", "transfer", "purchase", "production", "pos", "wholesale"] as const;
  return session.value?.can_owner ? ([...base, "owner"] as const) : base;
});

const locationLabel = computed(() => {
  const match = session.value?.warehouses?.find((row) => row.name === warehouse.value);
  return match?.warehouse_name || "No location selected";
});

const materialValue = computed(() => {
  const yards = rolls.value.reduce((sum, row) => sum + Number(row.length_yards || 0), 0);
  return yards * Number(rate.value || 0) * Number(exchange.value || 0);
});

onMounted(loadSession);
watch(session, (value) => {
  if (screen.value === "owner" && !value?.can_owner) screen.value = "receive";
});

async function loadSession() {
  loading.value = true;
  error.value = "";
  try {
    const context = await api<SessionContext>("sarathee_erp.api.get_session_context", undefined, false);
    session.value = context;
    if (context.signed_in) {
      supplier.value = context.defaults?.supplier || context.suppliers?.[0] || "";
      warehouse.value = context.warehouses?.[0]?.name || "";
      rate.value = context.defaults?.rate_per_yard_usd ?? 2;
      exchange.value = context.defaults?.exchange_rate ?? 300;
      freight.value = context.defaults?.freight_lkr ?? 6000;
    }
  } catch (err) {
    session.value = { signed_in: false };
    error.value = err instanceof Error ? err.message : "Could not load the session";
  } finally {
    loading.value = false;
  }
}

async function submitLogin() {
  busy.value = true;
  error.value = "";
  try {
    await signIn(email.value.trim(), password.value);
    await loadSession();
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Sign-in failed";
  } finally {
    busy.value = false;
  }
}

async function submitReceipt() {
  busy.value = true;
  error.value = "";
  result.value = null;
  try {
    result.value = await api<ReceiptResult>("sarathee_erp.api.receive_rolls", {
      idempotency_key: idempotencyKey.value,
      supplier: supplier.value,
      warehouse: warehouse.value,
      rolls: rolls.value.map((row) => ({
        roll_id: row.roll_id.trim(),
        length_yards: Number(row.length_yards),
      })),
      rate_per_yard_usd: Number(rate.value),
      exchange_rate: Number(exchange.value),
      freight_lkr: Number(freight.value),
    });
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Receipt failed";
  } finally {
    busy.value = false;
  }
}

function anotherReceipt() {
  result.value = null;
  error.value = "";
  idempotencyKey.value = crypto.randomUUID();
  rolls.value = rolls.value.map((row) => ({ ...row, roll_id: "" }));
}

async function logout() {
  await signOut();
  session.value = { signed_in: false };
  result.value = null;
  password.value = "";
}

function money(value: number) {
  return new Intl.NumberFormat("en-LK", {
    style: "currency",
    currency: "LKR",
    maximumFractionDigits: 2,
  }).format(value || 0);
}
</script>

<template>
  <div class="min-h-screen bg-paper text-ink">
    <header class="bg-denim text-paper">
      <div class="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-4">
        <div>
          <p class="text-xs uppercase tracking-[0.18em] text-paper/80">Sarathee Denim</p>
          <h1 class="text-xl font-semibold">Sarathee stock</h1>
        </div>
        <div class="rounded-md bg-denim-deep px-3 py-2 text-sm">
          <p class="text-xs uppercase tracking-wide text-paper/70">Current location</p>
          <p class="font-semibold">{{ session?.signed_in ? locationLabel : "Sign in required" }}</p>
        </div>
        <div v-if="session?.signed_in" class="text-right text-sm">
          <p>{{ session.full_name }}</p>
          <button class="underline" type="button" @click="logout">Sign out</button>
        </div>
      </div>
    </header>

    <main class="mx-auto max-w-5xl px-4 py-8">
      <p v-if="loading" class="text-stone-600">Loading…</p>

      <section v-else-if="!session?.signed_in" class="mx-auto max-w-md rounded-lg border border-stone-200 bg-white p-6 shadow-sm">
        <h2 class="text-lg font-semibold text-denim-deep">Staff sign in</h2>
        <p class="mt-1 text-sm text-stone-600">Use the same Frappe session as the rest of the ERP. Colombo time, LKR books.</p>
        <form class="mt-5 space-y-4" @submit.prevent="submitLogin">
          <FormControl v-model="email" label="Email" type="email" required />
          <FormControl v-model="password" label="Password" type="password" required />
          <Button class="w-full" variant="solid" theme="gray" :loading="busy" type="submit">Sign in</Button>
        </form>
        <p v-if="error" class="mt-4 text-sm text-red-800">{{ error }}</p>
      </section>

      <div v-else>
        <nav class="mb-4 flex flex-wrap gap-2">
          <button v-for="item in screens" :key="item" type="button" class="rounded px-3 py-1 text-sm" :class="screen === item ? 'bg-denim text-paper' : 'bg-white text-denim'" @click="screen = item">
            {{ item }}
          </button>
        </nav>
      <section v-if="screen === 'receive'" class="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <form class="rounded-lg border border-stone-200 bg-white p-6 shadow-sm" @submit.prevent="submitReceipt">
          <h2 class="text-lg font-semibold text-denim-deep">Roll receipt</h2>
          <p class="mt-1 text-sm text-stone-600">
            Yards in, USD price, LKR exchange, then freight allocated by length.
          </p>
          <div class="mt-5 grid gap-4 sm:grid-cols-2">
            <FormControl v-model="supplier" label="Supplier" type="text" required />
            <label class="block text-sm">
              <span class="mb-1.5 block font-medium">Location</span>
              <select v-model="warehouse" class="w-full rounded-md border border-stone-300 bg-white px-3 py-2" required>
                <option v-for="row in session.warehouses" :key="row.name" :value="row.name">
                  {{ row.warehouse_name }}
                </option>
              </select>
            </label>
            <FormControl v-model="rate" label="USD per yard" type="number" required />
            <FormControl v-model="exchange" label="LKR per USD" type="number" required />
            <FormControl v-model="freight" label="Freight (LKR)" type="number" required />
          </div>

          <div class="mt-6 space-y-3">
            <div v-for="(row, index) in rolls" :key="index" class="grid gap-3 sm:grid-cols-2">
              <FormControl v-model="row.roll_id" :label="`Roll ${index + 1} ID`" type="text" required />
              <FormControl v-model="row.length_yards" label="Yards" type="number" required />
            </div>
          </div>

          <p class="mt-4 text-sm text-stone-700">
            Material value {{ money(materialValue) }} before freight.
          </p>
          <Button class="mt-4" variant="solid" theme="gray" :loading="busy" :disabled="!session.can_receive" type="submit">
            Receive rolls
          </Button>
          <p v-if="!session.can_receive" class="mt-2 text-sm text-red-800">
            This login cannot receive into an assigned warehouse.
          </p>
          <p v-if="error" class="mt-3 text-sm text-red-800">{{ error }}</p>
        </form>

        <aside class="rounded-lg border border-stone-200 bg-white p-6 shadow-sm">
          <h2 class="text-lg font-semibold text-denim-deep">Result</h2>
          <p v-if="!result" class="mt-2 text-sm text-stone-600">Nothing posted yet. A second click of the same receipt returns the original posting.</p>
          <div v-else class="mt-3 space-y-3 text-sm">
            <p v-if="result.duplicate" class="rounded bg-amber-50 px-2 py-1 text-amber-950">
              Duplicate submit. The original receipt was returned and was not posted again.
            </p>
            <p><span class="text-stone-500">Receipt</span><br />{{ result.fabric_receipt }}</p>
            <p><span class="text-stone-500">Purchase receipt</span><br />{{ result.purchase_receipt }}</p>
            <p><span class="text-stone-500">Landed cost</span><br />{{ result.landed_cost_voucher }}</p>
            <ul class="space-y-2">
              <li v-for="roll in result.rolls" :key="roll.roll_id" class="rounded border border-stone-200 px-3 py-2">
                <p class="font-medium">{{ roll.roll_id }}</p>
                <p>{{ roll.original_length }} {{ roll.uom }} received, {{ roll.remaining_length }} remaining</p>
                <p>{{ money(roll.cost) }} · {{ money(roll.cost_per_yard) }} / yard</p>
              </li>
            </ul>
            <Button variant="subtle" type="button" @click="anotherReceipt">New receipt</Button>
          </div>
        </aside>
      </section>
      <ProductionPanel
        v-else-if="screen === 'production'"
        :user="session.user || ''"
        :warehouse="warehouse"
        :warehouses="session.warehouses || []"
        :can-manufacture="Boolean(session.can_manufacture)"
        :can-operate="Boolean(session.can_operate)"
      />
      <OwnerPanel
        v-else-if="screen === 'owner' && session.can_owner"
        :warehouse="warehouse"
        :warehouses="session.warehouses || []"
      />
      <PosPanel
        v-else-if="screen === 'pos'"
        :user="session.user || ''"
        :warehouse="warehouse"
        :warehouses="session.warehouses || []"
      />
      <WholesalePanel
        v-else-if="screen === 'wholesale'"
        :user="session.user || ''"
        :warehouse="warehouse"
        :warehouses="session.warehouses || []"
      />
      <Phase2Panels
        v-else
        :user="session.user || ''"
        :screen="screen as 'lookup' | 'transfer' | 'purchase'"
        :warehouse="warehouse"
        :warehouses="session.warehouses || []"
      />
      </div>
    </main>
  </div>
</template>
