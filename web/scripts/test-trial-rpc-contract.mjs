import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { isTrialRpcResult } from "../src/lib/trial-rpc-contract.ts";
const now = Date.parse("2026-12-28T12:00:00Z");
test("requires typed explicit success and a future database expiry; errors are explicit", () => {
  for (const value of [null, undefined, [], {}, "unavailable",
      {success:"false"}, {success:1}, {success:true},
      {success:true,expires_at:"bad"}, {success:true,expires_at:"2026-12-28T12:00:00Z"},
      {success:true,expires_at:"2026-12-27T12:00:00Z"},
      {success:true,expires_at:"2026-12-31T12:00:00Z",message:{a:1}}]) {
    assert.equal(isTrialRpcResult(value,now),false);
  }
  assert.equal(isTrialRpcResult({success:false,error:"TRIAL_ALREADY_USED"},now),true);
  assert.equal(isTrialRpcResult({success:true,expires_at:"2026-12-31T12:00:00+00:00"},now),true);
});
test("fallback route guards malformed RPC before activation/provisioning and rejects invalid JSON", () => {
  const src=readFileSync(new URL("../src/app/api/subscription/trial/route.ts",import.meta.url),"utf8");
  const post=src.slice(src.indexOf("export async function POST"));
  assert.ok(post.indexOf("if (!isTrialRpcResult(rpcData))") >= 0);
  assert.ok(post.indexOf("if (!isTrialRpcResult(rpcData))") < post.indexOf("invalidateViewerPlanCache(user.id)"));
  assert.ok(post.indexOf("if (!isTrialRpcResult(rpcData))") < post.indexOf("await createProTelegramInvite"));
  assert.ok(post.includes('error: "Invalid JSON"') && post.includes("RPC_INVALID_RESULT"));
  assert.ok(post.includes("const trialExpiresAt = rpcData.expires_at;"));
  assert.ok(src.includes("private, no-store, max-age=0"));
});
