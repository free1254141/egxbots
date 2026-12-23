/** @jest-environment jsdom */
import { render, screen, waitFor } from "@testing-library/react";
import AutomationNotificationResult, { getOwnedAutomationResult } from "../AutomationNotificationResult";

const OWNER = "11111111-1111-4111-8111-111111111111";
const OTHER = "22222222-2222-4222-8222-222222222222";
const SESSION = "33333333-3333-4333-8333-333333333333";
const MESSAGE = "837";
let mockOwner = OWNER;
let mockData: any;
let mockError: any = null;
const mockBuilder = {
    select: jest.fn().mockReturnThis(),
    eq: jest.fn().mockReturnThis(),
    maybeSingle: jest.fn(async () => ({ data: mockData, error: mockError })),
};
const mockFrom = jest.fn(() => mockBuilder);
jest.mock("@/contexts/AuthContext", () => ({
    useAuth: () => ({ user: { id: mockOwner }, session: { user: { id: mockOwner } }, loading: false }),
}));
jest.mock("@/lib/supabase/browser", () => ({
    createSupabaseBrowserClient: () => ({ from: mockFrom }),
}));
jest.mock("@/components/chat/FormattedChatMessage", () => ({
    FormattedChatMessage: ({ content }: { content: string }) => <p>{content}</p>,
}));

beforeEach(() => {
    mockOwner = OWNER;
    mockError = null;
    mockData = {
        id: 837, session_id: SESSION, user_id: OWNER, role: "assistant",
        content: "Exact saved report from an older execution", created_at: "2026-12-23T05:30:00Z",
        metadata: { chat_source: "scheduled_automation" },
        ai_chat_sessions: { id: SESSION, user_id: OWNER, title: "Portfolio report" },
    };
    jest.clearAllMocks();
});

test("opens the exact older saved report with owner and session-bound query (no history pagination)", async () => {
    render(<AutomationNotificationResult sessionId={SESSION} messageId={MESSAGE} />);
    expect(await screen.findByText(mockData.content)).toBeTruthy();
    expect(mockFrom).toHaveBeenCalledTimes(1);
    expect(mockBuilder.eq).toHaveBeenCalledWith("id", MESSAGE);
    expect(mockBuilder.eq).toHaveBeenCalledWith("session_id", SESSION);
    expect(mockBuilder.eq).toHaveBeenCalledWith("user_id", OWNER);
    expect(mockBuilder.eq).toHaveBeenCalledWith("ai_chat_sessions.user_id", OWNER);
    expect(mockBuilder.eq).toHaveBeenCalledWith("metadata->>chat_source", "scheduled_automation");
    expect(mockBuilder.eq).toHaveBeenCalledWith("role", "assistant");
});

test("rejects another owner's message even if a mocked datasource returned it", async () => {
    mockOwner = OTHER;
    render(<AutomationNotificationResult sessionId={SESSION} messageId={MESSAGE} />);
    await waitFor(() => expect(screen.queryByText(/غير متاحة/)).toBeTruthy());
    expect(screen.queryByText(mockData.content)).toBeNull();
});

test("rejects a mismatched session owner and an ordinary assistant response", async () => {
    const client = { from: mockFrom } as any;
    mockData.ai_chat_sessions.user_id = OTHER;
    expect(await getOwnedAutomationResult(client, OWNER, SESSION, MESSAGE)).toBeNull();
    mockData.ai_chat_sessions.user_id = OWNER;
    mockData.metadata.chat_source = "chat";
    expect(await getOwnedAutomationResult(client, OWNER, SESSION, MESSAGE)).toBeNull();
});

test("invalid or missing notification targets never fall back to another report", async () => {
    const client = { from: mockFrom } as any;
    expect(await getOwnedAutomationResult(client, OWNER, SESSION, "../../admin")).toBeNull();
    expect(mockFrom).not.toHaveBeenCalled();
    mockData = null;
    render(<AutomationNotificationResult sessionId={SESSION} messageId={MESSAGE} />);
    await waitFor(() => expect(screen.queryByText(/غير متاحة/)).toBeTruthy());
    expect(screen.queryByText(/Exact saved report/)).toBeNull();
});

test("does not retain report on switching accounts", async () => {
    const { rerender } = render(<AutomationNotificationResult sessionId={SESSION} messageId={MESSAGE} />);
    expect(await screen.findByText(mockData.content)).toBeTruthy();
    mockOwner = OTHER;
    rerender(<AutomationNotificationResult sessionId={SESSION} messageId={MESSAGE} />);
    expect(screen.queryByText(mockData.content)).toBeNull();
    await waitFor(() => expect(screen.queryByText(/غير متاحة/)).toBeTruthy());
});
