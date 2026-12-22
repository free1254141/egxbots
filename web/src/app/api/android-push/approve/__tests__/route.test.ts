/** @jest-environment node */
import { NextRequest } from "next/server";
import { GET } from "../route";
import {
  approvePendingRegistration,
  nativePushDisabledForUser,
  recordApproveOutcome,
} from "@/lib/native-push-store";

const mockGetUser = jest.fn();
jest.mock("@/lib/supabase/server", () => ({
  createSupabaseServerClient: async () => ({ auth: { getUser: mockGetUser } }),
}));
jest.mock("@/lib/supabase/route-data", () => ({ getSupabaseServiceClient: () => ({}) }));
jest.mock("@/lib/native-push-store", () => ({
  approvePendingRegistration: jest.fn(),
  nativePushDisabledForUser: jest.fn(),
  recordApproveOutcome: jest.fn(),
}));

const code = "a".repeat(43);
const get = () =>
  GET(new NextRequest(`https://egxbots.com/api/android-push/approve?code=${code}`));

beforeEach(() => {
  jest.resetAllMocks();
  (nativePushDisabledForUser as jest.Mock).mockResolvedValue(false);
  (approvePendingRegistration as jest.Mock).mockResolvedValue(true);
  (recordApproveOutcome as jest.Mock).mockResolvedValue(undefined);
});

test("readable session approves and lands back in the app", async () => {
  mockGetUser.mockResolvedValue({ data: { user: { id: "owner" } }, error: null });
  const response = await get();
  expect(approvePendingRegistration).toHaveBeenCalledWith(
    expect.anything(),
    expect.objectContaining({ userId: "owner" }),
  );
  expect(response.headers.get("location")).toContain("push=linked");
});

test("unreadable session records the outcome and lands on the client completion page", async () => {
  // Expired access token: signed in, but the server cannot read it.
  mockGetUser.mockResolvedValue({ data: { user: null }, error: new Error("expired") });
  const response = await get();
  expect(approvePendingRegistration).not.toHaveBeenCalled();
  expect(recordApproveOutcome).toHaveBeenCalledWith(
    expect.anything(),
    expect.objectContaining({ outcome: "no_session" }),
  );
  const location = response.headers.get("location") || "";
  expect(location).toContain("/profile/android-push");
  expect(location).toContain(`approve_code=${code}`);
  expect(location).not.toContain("/login");
});

test("account opt-out records the outcome instead of silently dropping approval", async () => {
  mockGetUser.mockResolvedValue({ data: { user: { id: "owner" } }, error: null });
  (nativePushDisabledForUser as jest.Mock).mockResolvedValue(true);
  const response = await get();
  expect(approvePendingRegistration).not.toHaveBeenCalled();
  expect(recordApproveOutcome).toHaveBeenCalledWith(
    expect.anything(),
    expect.objectContaining({ outcome: "account_opt_out" }),
  );
  expect(response.headers.get("location")).toContain("approve_code=");
});
