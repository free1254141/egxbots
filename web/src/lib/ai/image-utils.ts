/**
 * Client-side image preparation for ARTORO chat attachments.
 *
 * Background: `HTMLImageElement.onload` can fire before Chrome has decoded the
 * bitmap for a large photo. Drawing at that moment silently paints nothing, so
 * the canvas keeps the white fill and `toDataURL()` returns a small, blank JPEG.
 * That is exactly how a real portfolio screenshot reached the vision model as a
 * white rectangle.
 *
 * Strategy: wait (bounded) for `img.decode()`, draw, then verify the canvas is
 * not blank. Anything suspicious falls back to the original data URL, which the
 * backend normalises before calling the vision model.
 */

export type PixelSample = {
    width: number;
    height: number;
    /** RGBA bytes sampled on a grid. */
    data: Uint8ClampedArray | number[];
};

const DECODE_TIMEOUT_MS = 4000;

/** True when every sampled pixel is (near) pure white — i.e. nothing was drawn. */
export function isBlankSample(sample: PixelSample | null, threshold = 245): boolean {
    if (!sample || !sample.data || sample.data.length < 4) return true;
    const data = sample.data;
    for (let i = 0; i + 3 < data.length; i += 4) {
        if (data[i] < threshold || data[i + 1] < threshold || data[i + 2] < threshold) {
            return false;
        }
    }
    return true;
}

function loadImageElement(src: string): Promise<HTMLImageElement | null> {
    return new Promise((resolve) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => resolve(null);
        img.src = src;
    });
}

/** `createImageBitmap` decodes off the main thread and is far more reliable than onload. */
function dataUrlToBlob(dataUrl: string): Blob | null {
    try {
        const comma = dataUrl.indexOf(",");
        if (comma < 0) return null;
        const header = dataUrl.slice(0, comma);
        const b64 = dataUrl.slice(comma + 1);
        const mime = /data:([^;]+)/.exec(header)?.[1] || "image/jpeg";
        const binary = atob(b64);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
        return new Blob([bytes], { type: mime });
    } catch {
        return null;
    }
}

async function decodeToBitmap(dataUrl: string): Promise<ImageBitmap | null> {
    if (typeof createImageBitmap !== "function" || typeof Blob !== "function") return null;
    const blob = dataUrlToBlob(dataUrl);
    if (!blob) return null;
    try {
        return await withTimeout(createImageBitmap(blob), DECODE_TIMEOUT_MS);
    } catch {
        return null;
    }
}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T | null> {
    return new Promise((resolve) => {
        let settled = false;
        const timer = setTimeout(() => {
            if (!settled) {
                settled = true;
                resolve(null);
            }
        }, ms);
        promise.then(
            (value) => {
                if (!settled) {
                    settled = true;
                    clearTimeout(timer);
                    resolve(value);
                }
            },
            () => {
                if (!settled) {
                    settled = true;
                    clearTimeout(timer);
                    resolve(null);
                }
            }
        );
    });
}

function sampleCanvas(ctx: CanvasRenderingContext2D, width: number, height: number): PixelSample | null {
    try {
        // One readback, then sample the buffer: per-pixel getImageData is very slow
        // on software-rendered canvases.
        const pixels = ctx.getImageData(0, 0, width, height).data;
        const cols = Math.min(24, width);
        const rows = Math.min(24, height);
        const data: number[] = [];
        for (let r = 0; r < rows; r += 1) {
            const y = Math.min(height - 1, Math.floor((r + 0.5) * (height / rows)));
            for (let c = 0; c < cols; c += 1) {
                const x = Math.min(width - 1, Math.floor((c + 0.5) * (width / cols)));
                const idx = (y * width + x) * 4;
                data.push(pixels[idx], pixels[idx + 1], pixels[idx + 2], pixels[idx + 3]);
            }
        }
        return { width, height, data };
    } catch {
        return null;
    }
}

/**
 * Resizes/compresses a `data:image/...;base64,...` URL for the vision pipeline.
 * Falls back to the original string whenever the browser cannot decode it, the
 * decode takes too long, or the canvas comes out blank — a broken conversion
 * must never reach the model.
 */
export async function compressAndResizeImage(
    base64Str: string,
    maxDim = 1600,
    quality = 0.85
): Promise<string> {
    if (!base64Str || typeof base64Str !== "string") return base64Str;

    // Prefer createImageBitmap: it resolves only with a fully decoded bitmap, so
    // the canvas draw can never be a silent no-op.
    const bitmap = await decodeToBitmap(base64Str);
    let source: CanvasImageSource | null = bitmap;
    let width = bitmap?.width || 0;
    let height = bitmap?.height || 0;

    if (!source) {
        const img = await loadImageElement(base64Str);
        if (!img) return base64Str;
        if (typeof img.decode === "function") {
            await withTimeout(img.decode(), DECODE_TIMEOUT_MS);
        }
        width = img.naturalWidth || img.width;
        height = img.naturalHeight || img.height;
        if (!width || !height) return base64Str;
        source = img;
    }

    let targetWidth = width;
    let targetHeight = height;
    if (width > maxDim || height > maxDim) {
        if (width > height) {
            targetHeight = Math.max(1, Math.round((height * maxDim) / width));
            targetWidth = maxDim;
        } else {
            targetWidth = Math.max(1, Math.round((width * maxDim) / height));
            targetHeight = maxDim;
        }
    }

    const canvas = document.createElement("canvas");
    canvas.width = targetWidth;
    canvas.height = targetHeight;
    const ctx = canvas.getContext("2d");
    if (!ctx) return base64Str;

    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, targetWidth, targetHeight);
    try {
        ctx.drawImage(source, 0, 0, targetWidth, targetHeight);
    } catch {
        return base64Str;
    } finally {
        if (bitmap && typeof bitmap.close === "function") bitmap.close();
    }

    // A blank canvas means the bitmap was still not ready: keep the original and
    // let the backend normalise it with a real decoder.
    if (isBlankSample(sampleCanvas(ctx, targetWidth, targetHeight))) {
        return base64Str;
    }

    try {
        const out = canvas.toDataURL("image/jpeg", quality);
        return out && out.length > 512 ? out : base64Str;
    } catch {
        return base64Str;
    }
}
