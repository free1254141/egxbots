/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import TelegramUserMessagePanel from "../TelegramUserMessagePanel";

describe("TelegramUserMessagePanel", () => {
    afterEach(() => jest.restoreAllMocks());

    it("posts the exact payload to the same-origin admin proxy and shows sent", async () => {
        global.fetch = jest.fn(async () => ({
            ok: true,
            status: 200,
            json: async () => ({ status: "sent", telegram_message_id: 4242 }),
        })) as any;

        render(<TelegramUserMessagePanel />);
        fireEvent.change(screen.getByTestId("tg-user-id"), {
            target: { value: "5c282ee7-0247-4639-b7a6-268153ff1bd4" },
        });
        fireEvent.change(screen.getByTestId("tg-idempotency-key"), {
            target: { value: "hesham-nps-reply-2027-01-02" },
        });
        fireEvent.change(screen.getByTestId("tg-text"), {
            target: { value: "أهلًا أستاذ هشام" },
        });
        fireEvent.click(screen.getByTestId("tg-send"));

        await waitFor(() => expect(screen.getByTestId("tg-result").textContent).toContain("4242"));
        expect(global.fetch).toHaveBeenCalledTimes(1);
        const [url, init] = (global.fetch as jest.Mock).mock.calls[0];
        expect(url).toBe("/api/admin/telegram/send-user-message");
        expect(JSON.parse(init.body)).toEqual({
            user_id: "5c282ee7-0247-4639-b7a6-268153ff1bd4",
            text: "أهلًا أستاذ هشام",
            idempotency_key: "hesham-nps-reply-2027-01-02",
        });
    });

    it("does not send with empty fields", () => {
        global.fetch = jest.fn() as any;
        render(<TelegramUserMessagePanel />);
        expect((screen.getByTestId("tg-send") as HTMLButtonElement).disabled).toBe(true);
        fireEvent.click(screen.getByTestId("tg-send"));
        expect(global.fetch).not.toHaveBeenCalled();
    });
});
