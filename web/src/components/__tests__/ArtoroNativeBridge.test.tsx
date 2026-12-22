/** @jest-environment jsdom */
import { act, render, waitFor } from "@testing-library/react";
import ArtoroNativeBridge, { nativeLinkState } from "../ArtoroNativeBridge";
jest.mock("@/lib/native-push-telemetry", () => ({ recordPushStage: jest.fn() }));
let mockUser: { id: string } | null = { id: "owner" };
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: mockUser, loading: false }) }));
/** Enrollment (pair/enable) fetches only; journey diagnostics are separate. */
function enrollFetches() {
  return (global.fetch as jest.Mock).mock.calls.filter(([, init]) => {
    try { return ["pair", "enable"].includes(JSON.parse(init?.body || "{}").action); }
    catch { return false; }
  });
}
function diagnosticEvents() {
  return (global.fetch as jest.Mock).mock.calls
    .map(([, init]) => { try { return JSON.parse(init?.body || "{}"); } catch { return {}; } })
    .filter((body) => body.action === "diagnostic")
    .map((body) => body.code ? `${body.event}:${body.code}` : body.event);
}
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
  await waitFor(() => expect(enrollFetches()).toHaveLength(1));
  await act(async () => {});
  mockUser = null; view.rerender(<ArtoroNativeBridge />);
  expect(channel.postMessage).toHaveBeenLastCalledWith(JSON.stringify({ type: "artoro.signout" }));
  mockUser = { id: "owner" }; view.rerender(<ArtoroNativeBridge />);
  await waitFor(() => expect(enrollFetches()).toHaveLength(2));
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
  expect((global.fetch as jest.Mock).mock.calls.filter(([url]) => url === "/api/android-apk-download")).toHaveLength(1);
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
  // Ready ack on connect, then the sign-out command.
  expect(channel.postMessage).toHaveBeenCalledTimes(2);
  expect(channel.postMessage).toHaveBeenCalledWith(JSON.stringify({type:"artoro.ready.ack"}));
  expect(channel.postMessage).toHaveBeenCalledWith(JSON.stringify({type:"artoro.signout"}));
  expect(enrollFetches()).toHaveLength(1);
});
test.each([[503,3],[409,1]])("bounded retries for HTTP %i", async (status, attempts) => {
  jest.useFakeTimers();
  try {
    global.fetch = jest.fn().mockResolvedValue({ ok:false, status });
    render(<ArtoroNativeBridge />);
    await act(async () => { connectPhone(); });
    await act(async () => { await jest.advanceTimersByTimeAsync(60000); });
    expect(enrollFetches()).toHaveLength(attempts);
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
  expect(enrollFetches()).toHaveLength(1);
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
  expect(enrollFetches()).toHaveLength(0);
  await act(async () => { window.dispatchEvent(new Event("artoro-enable-current", {cancelable:true})); });
  expect(enrollFetches()).toHaveLength(1);
  expect(fetch).toHaveBeenCalledWith("/api/android-push/native",expect.objectContaining({ body: JSON.stringify({action:"enable",visitor_id:"request-1"}) }));
});

test("transient native failure retries with a fresh grant; permission denial does not", async () => {
  jest.useFakeTimers();
  try {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
    render(<ArtoroNativeBridge />);
    const channel = connectPhone();
    await act(async () => {});
    expect(enrollFetches()).toHaveLength(1);
    channel.onmessage?.(new MessageEvent("message", { data: JSON.stringify({
      type: "artoro.enrolled", requestId: "request-1", ok: false, errorCode: "TOKEN_TIMEOUT",
    }) }));
    await act(async () => { await jest.advanceTimersByTimeAsync(3000); });
    expect(enrollFetches()).toHaveLength(2);
    channel.onmessage?.(new MessageEvent("message", { data: JSON.stringify({
      type: "artoro.enrolled", requestId: "request-1", ok: false, errorCode: "PERMISSION_DENIED",
    }) }));
    await act(async () => { await jest.advanceTimersByTimeAsync(60000); });
    window.dispatchEvent(new Event("online"));
    window.dispatchEvent(new Event("focus"));
    await act(async () => { await jest.advanceTimersByTimeAsync(60000); });
    expect(enrollFetches()).toHaveLength(2);
    expect(diagnosticEvents()).toEqual(expect.arrayContaining([
      "native_ready", "grant_issued", "registration_started",
      "registration_failed:TOKEN_TIMEOUT", "permission_denied:PERMISSION_DENIED",
    ]));
    const bodies = (global.fetch as jest.Mock).mock.calls.map(([, init]) => String(init?.body || ""));
    expect(bodies.join(" ")).not.toContain("A".repeat(43).slice(0, 20) + "diagnostic");
    for (const body of bodies.filter((b) => b.includes("diagnostic"))) {
      expect(body).not.toContain("A".repeat(43));
    }
  } finally { jest.useRealTimers(); }
});

test("native device facts ride along diagnostics and pairing, sanitized", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  render(<ArtoroNativeBridge />);
  // New APKs send device facts just before the ready string; extra fields
  // a hostile/buggy bridge might add must never be forwarded.
  window.dispatchEvent(new MessageEvent("message", {
    origin: "https://egxbots.com",
    data: JSON.stringify({
      type: "artoro.native.device.v1",
      device: {
        app_version: "1.0.5", app_version_code: 5, android_version: "14",
        android_sdk: 34, manufacturer: "samsung", model: "SM-A145F",
        token: "fcm-secret", user_id: "owner", serial: "R5CX123",
      },
    }),
    ports: [],
  }));
  const channel = connectPhone();
  await waitFor(() => expect(enrollFetches()).toHaveLength(1));
  const bodies = (global.fetch as jest.Mock).mock.calls
    .map(([, init]) => { try { return JSON.parse(init?.body || "{}"); } catch { return {}; } });
  const expectedDevice = {
    app_version: "1.0.5", app_version_code: 5, android_version: "14",
    android_sdk: 34, manufacturer: "samsung", model: "SM-A145F",
  };
  expect(bodies.find((body) => body.action === "diagnostic" && body.event === "native_ready")?.device)
    .toEqual(expectedDevice);
  expect(bodies.find((body) => body.action === "pair")?.device).toEqual(expectedDevice);
  expect(JSON.stringify(bodies)).not.toContain("fcm-secret");
  expect(JSON.stringify(bodies)).not.toContain("R5CX123");

  channel.onmessage?.(new MessageEvent("message", { data: JSON.stringify({
    type: "artoro.enrolled", requestId: "request-1", ok: true, tokenOk: true,
  }) }));
  const after = (global.fetch as jest.Mock).mock.calls
    .map(([, init]) => { try { return JSON.parse(init?.body || "{}"); } catch { return {}; } });
  expect(after.find((body) => body.action === "diagnostic" && body.event === "linked")?.device)
    .toEqual(expectedDevice);
});

test("enrollment reply device facts are the fallback when the device message is missed", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  render(<ArtoroNativeBridge />);
  const channel = connectPhone();
  await waitFor(() => expect(enrollFetches()).toHaveLength(1));
  channel.onmessage?.(new MessageEvent("message", { data: JSON.stringify({
    type: "artoro.enrolled", requestId: "request-1", ok: true, tokenOk: true,
    device: { app_version: "1.0.5", android_version: "13", manufacturer: "Xiaomi", model: "Redmi Note 13" },
  }) }));
  const bodies = (global.fetch as jest.Mock).mock.calls
    .map(([, init]) => { try { return JSON.parse(init?.body || "{}"); } catch { return {}; } });
  expect(bodies.find((body) => body.action === "diagnostic" && body.event === "linked")?.device)
    .toEqual({ app_version: "1.0.5", android_version: "13", manufacturer: "Xiaomi", model: "Redmi Note 13" });
  // Reports sent before the reply (old-APK style ready) carried no device.
  expect(bodies.find((body) => body.action === "diagnostic" && body.event === "native_ready"))
    .not.toHaveProperty("device");
});

test("account opt-out from the server pauses without retrying", async () => {
  jest.useFakeTimers();
  try {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false, status: 409, json: async () => ({ error: "push_disabled", error_code: "ACCOUNT_OPT_OUT" }),
    });
    render(<ArtoroNativeBridge />);
    connectPhone();
    await act(async () => { await jest.advanceTimersByTimeAsync(60000); });
    expect(enrollFetches()).toHaveLength(1);
    expect(diagnosticEvents()).toContain("grant_failed:ACCOUNT_OPT_OUT");
  } finally { jest.useRealTimers(); }
});

test("re-announced ready without a new port restores native state and retries enrollment", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  render(<ArtoroNativeBridge />);
  const channel = connectPhone();
  await act(async () => {});
  expect(enrollFetches()).toHaveLength(1);
  // Transient failure pauses into the bounded retry schedule.
  channel.onmessage?.(new MessageEvent("message", { data: JSON.stringify({
    type: "artoro.enrolled", requestId: "request-1", ok: false, errorCode: "BRIDGE_TIMEOUT",
  }) }));
  // APK 1.0.7+ re-announces on resume over the existing channel: the
  // ready string arrives with no port and must re-drive enrollment.
  await act(async () => {
    window.dispatchEvent(new MessageEvent("message", {
      origin: "https://egxbots.com", data: "artoro.native.ready.v1", ports: [],
    }));
  });
  await waitFor(() => expect(enrollFetches()).toHaveLength(2));
  expect(nativeLinkState("owner").native).toBe(true);
  expect(nativeLinkState("owner").seenRecently).toBe(true);
});

test("stuck signingOut clears for a signed-in identity and enrollment resumes", async () => {
  jest.useFakeTimers();
  try {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
    render(<ArtoroNativeBridge />);
    connectPhone();
    await act(async () => {});
    expect(enrollFetches()).toHaveLength(1);
    // Sign-out starts but identity never passes through "no user"
    // (same account signs straight back in): the flag used to stick.
    window.dispatchEvent(new Event("artoro-local-signout"));
    await act(async () => { await jest.advanceTimersByTimeAsync(31000); });
    window.dispatchEvent(new Event("focus"));
    await act(async () => {});
    expect(enrollFetches()).toHaveLength(2);
    expect(diagnosticEvents()).toContain("signout_stuck_recovered");
  } finally { jest.useRealTimers(); }
});

test("local opt-out and lost bridge leave journey diagnostics", async () => {
  localStorage.setItem("artoro:push:phone:owner", "off");
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  render(<ArtoroNativeBridge />);
  connectPhone();
  await act(async () => {});
  expect(enrollFetches()).toHaveLength(0);
  expect(diagnosticEvents()).toContain("local_opt_out:ACCOUNT_OPT_OUT");
});

test("bridge_not_ready is recorded only for installs seen natively recently", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  const view = render(<ArtoroNativeBridge />);
  await act(async () => {});
  // Ordinary browser: signed in, never native — no diagnostic, no enroll.
  expect(diagnosticEvents()).not.toContain("bridge_not_ready");
  expect(enrollFetches()).toHaveLength(0);
  view.unmount();
  // Same install after a native announcement, bridge state lost on
  // remount: the silent exit is now recorded.
  localStorage.setItem("artoro_native_ready_at", String(Date.now()));
  render(<ArtoroNativeBridge />);
  await act(async () => {});
  expect(diagnosticEvents()).toContain("bridge_not_ready");
});

test("real Custom Tabs transport: empty message carries the port, ready arrives on it", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  render(<ArtoroNativeBridge />);
  const channel = { start: jest.fn(), close: jest.fn(), postMessage: jest.fn() } as unknown as MessagePort;
  // Chromium PostMessageHandler posts "" + port when the channel opens;
  // native postMessages then arrive via port.onmessage, never window.
  window.dispatchEvent(new MessageEvent("message", {
    origin: "https://egxbots.com", data: "", ports: [channel],
  }));
  expect(enrollFetches()).toHaveLength(0);
  channel.onmessage?.(new MessageEvent("message", { data: JSON.stringify({
    type: "artoro.native.device.v1",
    device: { app_version: "1.0.8", app_version_code: 9, android_version: "10", android_sdk: 29, manufacturer: "TECNO", model: "KE5j" },
  }) }));
  channel.onmessage?.(new MessageEvent("message", { data: "artoro.native.ready.v1" }));
  await waitFor(() => expect(enrollFetches()).toHaveLength(1));
  expect(channel.postMessage).toHaveBeenCalledWith(JSON.stringify({ type: "artoro.ready.ack" }));
  expect(channel.postMessage).toHaveBeenCalledWith(JSON.stringify({
    type: "artoro.enroll", grant: "A".repeat(43), requestId: "request-1",
  }));
  expect(diagnosticEvents()).toEqual(expect.arrayContaining([
    "bridge_port_captured", "native_ready", "signed_in", "grant_issued",
  ]));
  expect(nativeLinkState("owner").native).toBe(true);
});

test("port queued by inline head script before hydration is drained on mount", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ code: "A".repeat(43) }) });
  const channel = { start: jest.fn(), close: jest.fn(), postMessage: jest.fn() } as unknown as MessagePort;
  // Channel opened (empty message + port) before React mounted; the
  // inline script queued it and native messages wait on the unstarted port.
  (window as any).__artoroBridgeQueue = [{ origin: "https://www.egxbots.com", data: "", port: channel }];
  render(<ArtoroNativeBridge />);
  channel.onmessage?.(new MessageEvent("message", { data: "artoro.native.ready.v1" }));
  await waitFor(() => expect(enrollFetches()).toHaveLength(1));
  expect(channel.postMessage).toHaveBeenCalledWith(JSON.stringify({ type: "artoro.ready.ack" }));
  expect(diagnosticEvents()).toEqual(expect.arrayContaining([
    "bridge_port_captured", "native_ready", "signed_in", "grant_issued",
  ]));
  delete (window as any).__artoroBridgeQueue;
});
