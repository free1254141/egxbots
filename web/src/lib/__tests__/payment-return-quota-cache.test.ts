/** @jest-environment jsdom */
import { hfAuthFetch } from "../hf-browser-client";
import { fetchUserQuotaCached, invalidateUserQuotaCache, replacementUserQuota } from "../user-quota-client";
jest.mock("../hf-browser-client", () => ({ hfAuthFetch: jest.fn() }));
const request = hfAuthFetch as jest.Mock;
const payload = (used: number) => ({ ok: true, plan: { id: "pro", is_pro: true }, quota: { chat_messages: { used } } });
const response = (used: number) => ({ ok: true, json: async () => payload(used) }) as Response;
describe("payment return quota ownership", () => {
  beforeEach(() => { invalidateUserQuotaCache(); request.mockReset(); });
  it("force refreshes only the intended owner's stale cache with the verified session bearer", async () => {
    request.mockResolvedValueOnce(response(261)).mockResolvedValueOnce(response(8)).mockResolvedValueOnce(response(0));
    await fetchUserQuotaCached("owner-a");
    await fetchUserQuotaCached("owner-b");
    expect(await fetchUserQuotaCached("owner-a", { force: true, accessToken: "owner-a-qa-token" })).toEqual(payload(0));
    expect(request).toHaveBeenLastCalledWith("/api/user/quota", { cache: "no-store", headers: { Authorization: "Bearer owner-a-qa-token" } }, { requireToken: true });
    expect(await replacementUserQuota("owner-b")).toEqual(payload(8));
  });
  it("drops a response arriving after the owner is switched/unmounted", async () => {
    const controller = new AbortController();
    let complete!: (response: Response) => void;
    request.mockImplementationOnce(() => new Promise<Response>(resolve => { complete = resolve; }));
    const pending = fetchUserQuotaCached("owner-a", { force: true, accessToken: "owner-a-qa-token", signal: controller.signal });
    await Promise.resolve();
    controller.abort();
    complete(response(0));
    expect(await pending).toBeNull();
    expect(await replacementUserQuota("owner-a")).toBeNull();
    expect(sessionStorage.getItem("egxbots_user_quota_v2:owner-a")).toBeNull();
    request.mockResolvedValueOnce(response(13));
    expect(await fetchUserQuotaCached("owner-b")).toEqual(payload(13));
  });
});