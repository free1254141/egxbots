/** @jest-environment jsdom */
import { act, render, waitFor } from "@testing-library/react";
import ArtoroNativeBridge, { nativeLinkState } from "../ArtoroNativeBridge";
jest.mock("@/lib/native-push-telemetry", () => ({ recordPushStage: jest.fn() }));
let mockUser: { id: string } | null = { id: "owner" };
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: mockUser, loading: false }) }));
beforeEach(() => { localStorage.clear(); localStorage.setItem("artoro_open_recorded_v2", "1"); mockUser = { id: "owner" }; Object.defineProperty(crypto, "randomUUID", { configurable: true, value: () => "request-1" }); });
test("ignores channels from foreign origins and does not query the server in ordinary browsers", () => {
  global.fetch = jest.fn();
  render(<ArtoroNativeBridge />);
  window.dispatchEvent(new MessageEvent("message", { origin: "https://evil.example", data: "artoro.native.ready.v1", ports: [] }));
  expect(fetch).not.toHaveBeenCalled();
});
test("signed-out launch, login, logout before ACK clears pending and permits login again", async () => {
  mockUser = null;
  const channel = { start: jest.fn(), close: jest.fn(), postMessage: jest.fn() } as unknown as MessagePort;
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "B".repeat(43) }) });
  const view = render(<ArtoroNativeBridge />);
  act(() => { window.dispatchEvent(new MessageEvent("message", { origin: "https://egxbots.com", data: "artoro.native.ready.v1", ports: [channel] })); });
  mockUser = { id: "owner" }; view.rerender(<ArtoroNativeBridge />);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  await act(async () => {});
  mockUser = null; view.rerender(<ArtoroNativeBridge />);
  expect(channel.postMessage).toHaveBeenLastCalledWith(JSON.stringify({ type: "artoro.signout" }));
  mockUser = { id: "owner" }; view.rerender(<ArtoroNativeBridge />);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
});
test("passes only a one-use grant through the validated native port", async () => {
  Object.defineProperty(crypto, "randomUUID", { configurable: true, value: () => "request-1" });
  const postMessage = jest.fn();
  const channel = { start: jest.fn(), close: jest.fn(), postMessage } as unknown as MessagePort;
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  render(<ArtoroNativeBridge />);
  window.dispatchEvent(new MessageEvent("message", { origin: "https://egxbots.com", data: "artoro.native.ready.v1", ports: [channel] }));
  await waitFor(() => expect(postMessage).toHaveBeenCalledWith(JSON.stringify({ type: "artoro.enroll", grant: "A".repeat(43), requestId: "request-1" })));
});

function connectPhone() {
  const channel = { start: jest.fn(), close: jest.fn(), postMessage: jest.fn() } as unknown as MessagePort;
  window.dispatchEvent(new MessageEvent("message", {
    origin: "https://egxbots.com", data: "artoro.native.ready.v1", ports: [channel],
  }));
  return channel;
}
test("one native opening without a login, independent of push", async () => {
  localStorage.clear();
  mockUser = null;
  global.fetch = jest.fn().mockResolvedValue({ ok: true });
  render(<ArtoroNativeBridge />);
  await act(async () => { connectPhone(); });
  await act(async () => { connectPhone(); });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith("/api/android-apk-download", expect.objectContaining({
    credentials: "omit", body: JSON.stringify({ event: "native_open", visitor_id: "request-1" }),
  }));
});
test("local logout cancels a delayed enrollment and never unlinks other devices", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  render(<ArtoroNativeBridge />);
  const channel = connectPhone();
  window.dispatchEvent(new Event("artoro-local-signout"));
  await act(async () => {});
  expect(channel.postMessage).toHaveBeenCalledTimes(1);
  expect(channel.postMessage).toHaveBeenCalledWith(JSON.stringify({type:"artoro.signout"}));
  expect(fetch).toHaveBeenCalledTimes(1);
});
test.each([[503,3],[409,1]])("bounded retries for HTTP %i", async (status, attempts) => {
  jest.useFakeTimers();
  try {
    global.fetch = jest.fn().mockResolvedValue({ ok:false, status });
    render(<ArtoroNativeBridge />);
    await act(async () => { connectPhone(); });
    await act(async () => { await jest.advanceTimersByTimeAsync(60000); });
    expect(fetch).toHaveBeenCalledTimes(attempts);
  } finally { jest.useRealTimers(); }
});
test("confirmation belongs only to the responding phone and signed-in account", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok:true, json:async () => ({ code:"A".repeat(43) }) });
  render(<ArtoroNativeBridge />);
  const channel = connectPhone();
  await act(async () => {});
  expect(nativeLinkState("owner").confirmed).toBe(false);
  channel.onmessage?.(new MessageEvent("message", {data: JSON.stringify({
    type:"artoro.enrolled", requestId:"request-1", ok:true,
  })}));
  expect(nativeLinkState("owner").confirmed).toBe(true);
  expect(nativeLinkState("other").confirmed).toBe(false);
  expect(window.dispatchEvent(new Event("artoro-disable-current", { cancelable: true }))).toBe(false);
  expect(channel.postMessage).toHaveBeenLastCalledWith(JSON.stringify({type:"artoro.signout"}));
  expect(nativeLinkState("owner").disabled).toBe(true);
  expect(nativeLinkState("other").disabled).toBe(false);
  window.dispatchEvent(new Event("focus"));
  connectPhone();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(nativeLinkState("owner").confirmed).toBe(false);
});
test("phone opt-out survives sign-in and remount until local activation", async () => {
  localStorage.setItem("artoro:push:phone:owner", "off");
  global.fetch = jest.fn().mockResolvedValue({ ok:true, json:async () => ({code:"A".repeat(43)}) });
  const view = render(<ArtoroNativeBridge />);
  connectPhone();
  mockUser = null; view.rerender(<ArtoroNativeBridge />);
  mockUser = {id:"owner"}; view.rerender(<ArtoroNativeBridge />);
  view.unmount();
  render(<ArtoroNativeBridge />);
  connectPhone();
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => { window.dispatchEvent(new Event("artoro-enable-current", {cancelable:true})); });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith("/api/android-push/native",expect.objectContaining({ body: JSON.stringify({action:"enable"}) }));
});
