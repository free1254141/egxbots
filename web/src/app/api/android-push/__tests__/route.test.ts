/** @jest-environment node */
import { createECDH } from "node:crypto";
import { NextRequest } from "next/server";
import { GET, POST } from "../route";

const mockGetUser = jest.fn();
const mockGetService = jest.fn();
const mockSend = jest.fn();

jest.mock("@/lib/supabase/server", () => ({
    createSupabaseServerClient: async () => ({ auth: { getUser: mockGetUser } }),
}));
jest.mock("@/lib/supabase/route-data", () => ({
    getSupabaseServiceClient: () => mockGetService(),
}));
jest.mock("web-push", () => ({
    __esModule: true,
    default: { sendNotification: (...args: unknown[]) => mockSend(...args) },
}));

const root = "https://egxbots.com";
const url = root + "/api/android-push";
const owner = "pilot-uid";
const endpoint = "https://fcm.googleapis.com/fcm/send/pilot:device_01";
const p256dh = createECDH("prime256v1").generateKeys().toString("base64url");
const auth = Buffer.alloc(16, 5).toString("base64url");
const device = { endpoint, p256dh, auth_key: auth, registration_id: "device-1" };
const subscription = { endpoint, keys: { p256dh, auth } };
const post = (body: object, origin = root) => POST(new NextRequest(url, {
    method: "POST", headers: { "content-type": "application/json", origin }, body: JSON.stringify(body),
}));

const previousEnv = process.env;
beforeEach(() => {
    jest.resetAllMocks();
    process.env = { ...previousEnv, ARTORO_PUSH_PILOT_USER_ID: owner,
        ARTORO_PUSH_VAPID_SUBJECT: "mailto:pilot@example.com", ARTORO_PUSH_PUBLIC_KEY: "public",
        ARTORO_PUSH_PRIVATE_KEY: "never-return-this" };
    mockGetUser.mockResolvedValue({ data: { user: { id: owner } } });
});
afterEach(() => { process.env = previousEnv; });

test("fails closed when disabled, without opening an auth or database request", async () => {
    delete process.env.ARTORO_PUSH_PRIVATE_KEY;
    const result = await GET(new NextRequest(url));
    expect(result.status).toBe(404);
    expect(result.headers.get("cache-control")).toContain("no-store");
    expect(mockGetUser).not.toHaveBeenCalled();
    expect(mockGetService).not.toHaveBeenCalled();
});

test("other users cannot look up or send to a pilot device", async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: "another-user" } } });
    expect((await GET(new NextRequest(url))).status).toBe(404);
    expect((await post({ action: "test", user_id: owner })).status).toBe(404);
    expect(mockGetService).not.toHaveBeenCalled();
    expect(mockSend).not.toHaveBeenCalled();
});

test("rejects cross-origin writes before authentication", async () => {
    expect((await post({ action: "test" }, "https://other.example")).status).toBe(403);
    expect(mockGetUser).not.toHaveBeenCalled();
});

test.each([
    "http://fcm.googleapis.com/fcm/send/token",
    "https://fcm.googleapis.com.evil.example/fcm/send/token",
    "https://fcm.googleapis.com:443/fcm/send/token",
    "https://fcm.googleapis.com/fcm/send/token\n",
    "https://fcm.googleapis.com/fcm/send/token?query=1",
    "https://127.0.0.1/fcm/send/token",
    "https://fcm.googleapis.com/other/token",
])("rejects an untrusted endpoint: %s", async (unsafe) => {
    mockGetService.mockReturnValue({ from: jest.fn() });
    expect((await post({ action: "enroll", subscription: { ...subscription, endpoint: unsafe } })).status).toBe(400);
    expect(mockSend).not.toHaveBeenCalled();
});

test("enrollment binds the browser keys to the verified account and does not reset cooldown", async () => {
    const upsert = jest.fn().mockResolvedValue({ error: null });
    mockGetService.mockReturnValue({ from: () => ({ upsert }) });
    expect((await post({ action: "enroll", user_id: "somebody-else", subscription })).status).toBe(200);
    const [record, options] = upsert.mock.calls[0];
    expect(record).toEqual({ user_id: owner, endpoint, p256dh, auth_key: auth, registration_id: expect.any(String) });
    expect(options).toEqual({ onConflict: "user_id" });
});

test("GET sends back only the public configuration", async () => {
    const query = { select: jest.fn().mockReturnThis(), eq: jest.fn().mockReturnThis(),
        maybeSingle: jest.fn().mockResolvedValue({ data: { user_id: owner } }) };
    mockGetService.mockReturnValue({ from: () => query });
    const result = await GET(new NextRequest(url));
    expect(await result.json()).toEqual({ publicKey: "public", enrolled: true });
    expect(query.eq).toHaveBeenCalledWith("user_id", owner);
});

function prepareSend(data: typeof device | null = device) {
    const query = {
        update: jest.fn().mockReturnThis(), eq: jest.fn().mockReturnThis(),
        delete: jest.fn().mockReturnThis(), lte: jest.fn().mockReturnThis(),
        select: jest.fn().mockReturnThis(), maybeSingle: jest.fn().mockResolvedValue({ data }),
    };
    mockGetService.mockReturnValue({ from: () => query });
    return query;
}

test("a test sends a generic payload to just the stored device after claiming cooldown", async () => {
    const query = prepareSend();
    const result = await post({ action: "test", title: "untrusted", subscription: { endpoint: "https://other.example" } });
    expect(await result.json()).toEqual({ accepted: true });
    expect(query.eq).toHaveBeenCalledWith("user_id", owner);
    expect(query.lte).toHaveBeenCalledWith("last_test_at", expect.any(String));
    expect(mockSend).toHaveBeenCalledWith(subscription, '{"kind":"artoro_android_test"}',
        expect.objectContaining({ TTL: 300, timeout: 5000 }));
});

test("no device or cooldown means no provider request", async () => {
    prepareSend(null);
    expect((await post({ action: "test" })).status).toBe(409);
    expect(mockSend).not.toHaveBeenCalled();
});

test("an expired push subscription removes the precise stored registration", async () => {
    const query = prepareSend();
    mockSend.mockRejectedValue({ statusCode: 410, body: "sensitive response" });
    const result = await post({ action: "test" });
    expect(result.status).toBe(410);
    expect(await result.json()).toEqual({ error: "reenroll" });
    expect(query.delete).toHaveBeenCalled();
    expect(query.eq).toHaveBeenCalledWith("registration_id", device.registration_id);
});

test("large input is rejected before it touches persistence", async () => {
    const result = await post({ action: "enroll", oversized: "x".repeat(4200) });
    expect(result.status).toBe(400);
    expect(mockGetService).not.toHaveBeenCalled();
});
