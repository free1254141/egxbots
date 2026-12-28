/** Validate the database's explicit activation result before provisioning access. */
export type TrialRpcResult =
  | { success: true; expires_at: string; message?: string | null }
  | { success: false; error?: string | null; message?: string | null };

export function isTrialRpcResult(value: unknown, now = Date.now()): value is TrialRpcResult {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const result = value as Record<string, unknown>;
  if (typeof result.success !== "boolean") return false;
  if (result.message != null && typeof result.message !== "string") return false;
  if (result.success === false) return result.error == null || typeof result.error === "string";
  return typeof result.expires_at === "string" && Date.parse(result.expires_at) > now;
}
