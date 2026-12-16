/** @jest-environment jsdom */
import { act, render, waitFor } from "@testing-library/react";
import ArtoroNativeBridge from "../ArtoroNativeBridge";
let mockUser: { id: string } | null = { id: "owner" };
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: mockUser, loading: false }) }));
beforeEach(() => { mockUser = { id: "owner" }; Object.defineProperty(crypto, "randomUUID", { configurable: true, value: () => "request-1" }); });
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
