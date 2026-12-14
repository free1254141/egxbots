/** @jest-environment jsdom */
import React from "react";
import { render } from "@testing-library/react";
import ArtoroAutoUpdate from "../ArtoroAutoUpdate";

const mockCheck = jest.fn();
const mockDispose = jest.fn();
let mockPath = "/";
let mockQuery = "source=twa";

jest.mock("next/navigation", () => ({
    usePathname: () => mockPath,
    useSearchParams: () => new URLSearchParams(mockQuery),
}));
jest.mock("@/lib/artoro-auto-update", () => ({
    watchArtoroRelease: () => ({ check: mockCheck, dispose: mockDispose }),
}));

test("checks on initial open, a new route and a query-backed tab, without a timer", () => {
    const original = process.env.NEXT_PUBLIC_ARTORO_RELEASE;
    process.env.NEXT_PUBLIC_ARTORO_RELEASE = "deployment_A";
    try {
        const view = render(<ArtoroAutoUpdate />);
        expect(mockCheck).toHaveBeenCalledTimes(1);
        mockPath = "/scanner/backtests";
        mockQuery = "tab=bots";
        view.rerender(<ArtoroAutoUpdate />);
        expect(mockCheck).toHaveBeenCalledTimes(2);
        mockQuery = "tab=fast_scanner";
        view.rerender(<ArtoroAutoUpdate />);
        expect(mockCheck).toHaveBeenCalledTimes(3);
        view.rerender(<ArtoroAutoUpdate />);
        expect(mockCheck).toHaveBeenCalledTimes(3);
        view.unmount();
        expect(mockDispose).toHaveBeenCalledTimes(1);
    } finally {
        if (original === undefined) delete process.env.NEXT_PUBLIC_ARTORO_RELEASE;
        else process.env.NEXT_PUBLIC_ARTORO_RELEASE = original;
    }
});
