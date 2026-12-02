/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { FormattedChatMessage } from "../FormattedChatMessage";

jest.mock("@/lib/supabase/browser", () => ({
    createSupabaseBrowserClient: () => ({
        auth: { getSession: jest.fn(async () => ({ data: { session: null } })) },
    }),
}));

describe("FormattedChatMessage 5-Star Rating Bar", () => {
    beforeEach(() => {
        window.localStorage.clear();
        global.fetch = jest.fn(async () => ({
            ok: true,
            status: 200,
            json: async () => ({ ok: true, id: "fb-web-1" }),
        })) as any;
    });

    afterEach(() => {
        jest.restoreAllMocks();
    });

    it("renders 5-star rating controls in Web Chat and submits star + reason", async () => {
        render(
            <FormattedChatMessage
                role="assistant"
                content="تحليل سهم فوري مكتمل."
                userQuery="حلل فوري"
                sessionId="sess-web-1"
            />
        );

        const star5 = screen.getByRole("button", { name: "تقييم 5 من 5" });
        expect(star5).toBeTruthy();
        fireEvent.click(star5);

        await waitFor(() => {
            expect(global.fetch).toHaveBeenCalledTimes(1);
            expect(screen.getByText("تقييمك (5/5):")).toBeTruthy();
        });
        const [, init] = (global.fetch as jest.Mock).mock.calls[0];
        const body = JSON.parse(String(init.body));
        expect(body.feedback_type).toBe("nps");
        expect(body.rating).toBe(5);
        expect(body.session_id).toBe("sess-web-1");

        // Clicking low rating (<= 3) reveals reason chips
        fireEvent.click(screen.getByRole("button", { name: "تقييم 2 من 5" }));
        await waitFor(() => {
            expect(screen.getByText("سعر أو رقم غير دقيق")).toBeTruthy();
        });
    });

    it("hides rating bar in Admin viewer when enableFeedback={false}", () => {
        render(
            <FormattedChatMessage
                role="assistant"
                content="رد للمراجعة في لوحة التحكم"
                enableFeedback={false}
            />
        );
        expect(screen.queryByRole("button", { name: "تقييم 5 من 5" })).toBeNull();
    });
});
