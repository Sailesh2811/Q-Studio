import { request } from "@/lib/api/client";

/**
 * The in-Studio admin calls (plans and batteries per organisation). Closed in production (Phase 2.5, answer
 * Q4): Qaulium Admin is the only admin interface there, the API answers these paths with 404, and this module
 * is imported only behind ADMIN_UI, so a production build contains none of it.
 */

export type AdminOrg = {
  id: string;
  name: string;
  personal: number;
  plan: string;
  level: number;
};

const json = (method: string, body: unknown): RequestInit => ({
  method,
  body: JSON.stringify(body),
});

export const adminApi = {
  orgs: () => request<AdminOrg[]>("/admin/orgs"),
  setPlan: (orgId: string, plan: string) =>
    request<{ plan: string }>(
      `/admin/orgs/${orgId}/plan`,
      json("PUT", { plan }),
    ),
  grant: (orgId: string, amount: number, note: string) =>
    request<{ level: number }>(
      `/admin/orgs/${orgId}/grant`,
      json("POST", { amount, note }),
    ),
};
