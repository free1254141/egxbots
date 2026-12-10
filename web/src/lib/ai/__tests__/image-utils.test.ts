import { compressAndResizeImage, isBlankSample } from "../image-utils";

describe("image-utils", () => {
    describe("isBlankSample", () => {
        it("treats a fully white sample as blank", () => {
            const data = new Uint8ClampedArray(16).fill(255);
            expect(isBlankSample({ width: 2, height: 2, data })).toBe(true);
        });

        it("detects visible content", () => {
            const data = new Uint8ClampedArray([255, 255, 255, 255, 255, 255, 255, 255, 10, 12, 14, 255]);
            expect(isBlankSample({ width: 3, height: 1, data })).toBe(false);
        });

        it("handles missing samples", () => {
            expect(isBlankSample(null)).toBe(true);
            expect(isBlankSample({ width: 0, height: 0, data: [] })).toBe(true);
        });
    });

    describe("compressAndResizeImage", () => {
        const original = global.Image;

        afterEach(() => {
            global.Image = original;
        });

        it("returns the input untouched when the browser cannot decode it", async () => {
            class FailingImage {
                onload: (() => void) | null = null;
                onerror: (() => void) | null = null;
                set src(_value: string) {
                    setTimeout(() => this.onerror?.(), 0);
                }
            }
            (global as unknown as { Image: unknown }).Image = FailingImage;

            const input = "data:image/jpeg;base64,broken";
            await expect(compressAndResizeImage(input)).resolves.toBe(input);
        });

        function installCanvas(rgb: [number, number, number], output: string) {
            const ctx = {
                fillStyle: "",
                fillRect: jest.fn(),
                drawImage: jest.fn(),
                getImageData: (_x: number, _y: number, w: number, h: number) => {
                    const data = new Uint8ClampedArray(w * h * 4);
                    for (let i = 0; i < data.length; i += 4) {
                        data[i] = rgb[0];
                        data[i + 1] = rgb[1];
                        data[i + 2] = rgb[2];
                        data[i + 3] = 255;
                    }
                    return { data };
                },
            };
            const canvas = {
                width: 0,
                height: 0,
                getContext: () => ctx,
                toDataURL: () => output,
            };
            const doc = { createElement: () => canvas };
            Object.defineProperty(global, "document", { value: doc, configurable: true, writable: true });
            return { canvas, ctx };
        }

        function installImage(width: number, height: number) {
            class StubImage {
                onload: (() => void) | null = null;
                onerror: (() => void) | null = null;
                width = width;
                height = height;
                naturalWidth = width;
                naturalHeight = height;
                decode = async () => undefined;
                set src(_value: string) {
                    setTimeout(() => this.onload?.(), 0);
                }
            }
            (global as unknown as { Image: unknown }).Image = StubImage;
        }

        it("keeps the original when the canvas would come out blank", async () => {
            // All-white readback: the draw silently painted nothing.
            installCanvas([255, 255, 255], "data:image/jpeg;base64,blank");
            installImage(800, 2000);

            const input = "data:image/jpeg;base64,real";
            await expect(compressAndResizeImage(input)).resolves.toBe(input);
        });

        it("returns the resized JPEG when the canvas has real pixels", async () => {
            const payload = "data:image/jpeg;base64," + "A".repeat(1200);
            const { canvas } = installCanvas([20, 30, 40], payload);
            installImage(800, 2000);

            const out = await compressAndResizeImage("data:image/jpeg;base64,real", 1600, 0.85);
            expect(out).toBe(payload);
            expect(canvas.width).toBe(640);
            expect(canvas.height).toBe(1600);
        });
    });
});
