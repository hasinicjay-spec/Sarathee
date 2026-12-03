export type Warehouse = {
  name: string;
  warehouse_name: string;
  company: string;
};

export type SessionContext = {
  signed_in: boolean;
  user?: string;
  full_name?: string;
  can_receive?: boolean;
  can_manufacture?: boolean;
  can_operate?: boolean;
  can_owner?: boolean;
  company?: string;
  currency?: string;
  country?: string;
  timezone?: string;
  warehouses?: Warehouse[];
  suppliers?: string[];
  defaults?: {
    supplier?: string;
    rate_per_yard_usd: number;
    exchange_rate: number;
    freight_lkr: number;
    uom: string;
  };
};

export type RollResult = {
  roll_id: string;
  supplier: string;
  original_length: number;
  remaining_length: number;
  warehouse: string;
  cost: number;
  cost_per_yard: number;
  uom: string;
};

export type ReceiptResult = {
  duplicate: boolean;
  fabric_receipt: string;
  purchase_receipt: string;
  landed_cost_voucher: string;
  rolls: RollResult[];
  material_value_lkr: number;
  freight_lkr: number;
};

function csrfToken(): string {
  const match = document.cookie.match(/(?:^|; )csrf_token=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

export async function api<T>(method: string, args?: Record<string, unknown>, post = true): Promise<T> {
  const response = await fetch(`/api/method/${method}`, {
    method: post ? "POST" : "GET",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-Frappe-CSRF-Token": csrfToken(),
    },
    body: post ? JSON.stringify(args || {}) : undefined,
  });
  const payload = await response.json();
  if (!response.ok || payload.exc || payload.exception) {
    throw new Error(messageFrom(payload));
  }
  return payload.message as T;
}

export async function signIn(email: string, password: string) {
  const body = new URLSearchParams({ usr: email, pwd: password });
  const response = await fetch("/api/method/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { Accept: "application/json", "Content-Type": "application/x-www-form-urlencoded" },
    body,
  });
  const payload = await response.json();
  if (!response.ok || payload.exc) {
    throw new Error(messageFrom(payload) || "Sign-in failed");
  }
}

export async function signOut() {
  await fetch("/api/method/logout", { method: "POST", credentials: "same-origin" });
}

function messageFrom(payload: { _server_messages?: string; exception?: string; message?: string }) {
  if (payload._server_messages) {
    try {
      const messages = JSON.parse(payload._server_messages) as string[];
      const first = messages[0] ? (JSON.parse(messages[0]) as { message?: string }) : {};
      if (first.message) return first.message.replace(/<[^>]+>/g, "");
    } catch {
      return payload._server_messages;
    }
  }
  if (payload.exception) return payload.exception.split(":").slice(1).join(":").trim();
  return payload.message || "Request failed";
}
