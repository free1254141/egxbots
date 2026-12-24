/**
 * @jest-environment jsdom
 */
import { render, screen } from "@testing-library/react";
import PhoneFormPortal from "./PhoneFormPortal";

function mockMatchMedia(matches: boolean) {
  window.matchMedia = jest.fn().mockImplementation((query: string) => ({
    matches,
    media: query,
    addEventListener: jest.fn(),
    removeEventListener: jest.fn(),
  }));
}

describe("PhoneFormPortal", () => {
  afterEach(() => {
    document.body.style.overflow = "";
    jest.restoreAllMocks();
  });

  it("portals the form to <body> on a phone so it escapes the section z-10 stacking context", () => {
    mockMatchMedia(true);
    render(
      <section className="relative z-10" data-testid="section">
        <PhoneFormPortal>
          <div role="dialog" aria-label="إضافة حيازة" />
        </PhoneFormPortal>
      </section>
    );
    const dialog = screen.getByRole("dialog", { name: "إضافة حيازة" });
    expect(dialog.parentElement).toBe(document.body);
    expect(screen.getByTestId("section").contains(dialog)).toBe(false);
    expect(document.body.style.overflow).toBe("hidden");
  });

  it("keeps the form inline on larger screens", () => {
    mockMatchMedia(false);
    render(
      <section className="relative z-10" data-testid="section">
        <PhoneFormPortal>
          <div role="dialog" aria-label="إضافة حيازة" />
        </PhoneFormPortal>
      </section>
    );
    const dialog = screen.getByRole("dialog", { name: "إضافة حيازة" });
    expect(screen.getByTestId("section").contains(dialog)).toBe(true);
    expect(document.body.style.overflow).toBe("");
  });

  it("restores background scroll when the phone form closes", () => {
    mockMatchMedia(true);
    const { unmount } = render(
      <PhoneFormPortal>
        <div role="dialog" aria-label="إضافة أتمتة" />
      </PhoneFormPortal>
    );
    expect(document.body.style.overflow).toBe("hidden");
    unmount();
    expect(document.body.style.overflow).toBe("");
  });
});
