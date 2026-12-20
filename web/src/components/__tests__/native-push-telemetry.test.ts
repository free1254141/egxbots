/** @jest-environment jsdom */
import { recordPushStage } from "@/lib/native-push-telemetry";
test("deduplicates successful stages and retries failed writes", async () => {
  localStorage.clear();
  Object.defineProperty(crypto, "randomUUID", { configurable: true, value: () => "random-visitor" });
  global.fetch = jest.fn().mockResolvedValue({ ok: true });
  recordPushStage("linked"); recordPushStage("linked");
  await Promise.resolve();
  expect(fetch).toHaveBeenCalledTimes(1);
  const args = (fetch as jest.Mock).mock.calls[0][1];
  expect(JSON.parse(args.body)).toEqual({event:"push_stage",stage:"linked",visitor_id:"random-visitor"});
  (fetch as jest.Mock).mockResolvedValue({ ok: false });
  recordPushStage("native_timeout");
  await Promise.resolve(); await Promise.resolve();
  recordPushStage("native_timeout");
  expect(fetch).toHaveBeenCalledTimes(3);
});
