/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import PortfolioGoalsCard from "./PortfolioGoalsCard";
import { hfAuthFetch } from "@/lib/hf-browser-client";

jest.mock("@/lib/hf-browser-client", () => ({ hfAuthFetch: jest.fn() }));

test("shows saved goals and sends a numeric target with its deadline", async () => {
  const fetcher = hfAuthFetch as jest.Mock;
  fetcher.mockResolvedValueOnce({ ok: true, json: async () => ({ status: "success", goals: [
    { id: "g1", title: "تقليل عدد الأسهم", baseline: 12, target: 5, deadline: "2027-02-01", status: "active" },
  ] }) });
  fetcher.mockResolvedValueOnce({ ok: true, json: async () => ({ status: "success", goal: { id: "g2" } }) });
  fetcher.mockResolvedValueOnce({ ok: true, json: async () => ({ status: "success", goals: [] }) });

  render(<PortfolioGoalsCard userId="account-a" isAr portfolioVersion={0} />);
  expect(await screen.findByText("تقليل عدد الأسهم")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("عدد الأسهم المستهدف"), { target: { value: "4" } });
  fireEvent.change(screen.getByLabelText("تاريخ انتهاء الهدف"), { target: { value: "2027-02-01" } });
  fireEvent.click(screen.getByText("حفظ الهدف"));
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith("/api/ai-chat/goals", expect.objectContaining({
    method: "POST", body: expect.stringContaining('"target":4'),
  }), { requireToken: true }));
});
