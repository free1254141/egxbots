/** @jest-environment jsdom */

import React from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { DisclosurePdfActions, DisclosurePdfPreview, useDisclosurePdf } from "./DisclosurePdfPreview";

jest.mock("@/lib/hf-browser-client", () => ({
  resolveHfAssetUrl: (path: string) => path,
}));

const fetchMock = jest.fn();
const create = jest.fn(() => "blob:verified-egts");
const revoke = jest.fn();
const originalFetch = global.fetch;
const originalCreate = URL.createObjectURL;
const originalRevoke = URL.revokeObjectURL;

function Preview({ id }: { id: string | null }) {
  const pdf = useDisclosurePdf(id);
  return (
    <>
      <DisclosurePdfPreview pdf={pdf} title="EGTS filing" isAr={false} className="" />
      <DisclosurePdfActions url={pdf.url} symbol="EGTS" isAr={false} />
    </>
  );
}

function reply(contentType: string, magic: string, ok = true) {
  return {
    ok,
    headers: { get: () => contentType },
    blob: jest.fn(async () => ({ slice: () => ({ text: async () => magic }) })),
  };
}

beforeEach(() => {
  fetchMock.mockReset();
  create.mockClear();
  revoke.mockClear();
  global.fetch = fetchMock;
  URL.createObjectURL = create;
  URL.revokeObjectURL = revoke;
});

afterEach(() => {
  cleanup();
  global.fetch = originalFetch;
  URL.createObjectURL = originalCreate;
  URL.revokeObjectURL = originalRevoke;
});

test.each([
  ["application/json", '{"err', false],
  ["application/json", '{"err', true],
  ["application/pdf", '{"err', true],
])("does not render or offer downloads for an error response", async (type, magic, ok) => {
  fetchMock.mockResolvedValue(reply(type, magic, ok));
  render(<Preview id="egts" />);
  await screen.findByText(/PDF is unavailable/);
  expect(screen.queryByTitle("EGTS filing")).toBeNull();
  expect(screen.queryByText("Download PDF")).toBeNull();
  expect(create).not.toHaveBeenCalled();
});

test("renders and downloads the same checked bytes, then frees them on close", async () => {
  fetchMock.mockResolvedValue(reply("application/pdf", "%PDF-"));
  const { rerender } = render(<Preview id={null} />);
  expect(fetchMock).not.toHaveBeenCalled();
  rerender(<Preview id="egts" />);
  const frame = await screen.findByTitle("EGTS filing");
  expect(frame.getAttribute("src")).toBe("blob:verified-egts#view=FitH");
  expect(screen.getByText("Download PDF").getAttribute("href")).toBe("blob:verified-egts");
  expect(screen.getByText("Open PDF").getAttribute("href")).toBe("blob:verified-egts");
  expect(fetchMock).toHaveBeenCalledTimes(1);
  rerender(<Preview id={null} />);
  await waitFor(() => expect(revoke).toHaveBeenCalledWith("blob:verified-egts"));
});

test("switching documents does not display or download an old response", async () => {
  fetchMock.mockResolvedValueOnce(reply("application/pdf", "%PDF-"));
  fetchMock.mockImplementationOnce(() => new Promise(() => {}));
  const { rerender } = render(<Preview id="older" />);
  await screen.findByTitle("EGTS filing");
  rerender(<Preview id="newer" />);
  expect(screen.queryByTitle("EGTS filing")).toBeNull();
  expect(screen.queryByText("Download PDF")).toBeNull();
  expect(screen.getByRole("status").textContent).toMatch(/Loading/);
});
