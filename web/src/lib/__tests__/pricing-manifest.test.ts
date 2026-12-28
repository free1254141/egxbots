/** @jest-environment node */
import { readFileSync } from "node:fs";
import { join } from "node:path";

test("ARTORO PWA keeps local, correctly sized maskable icons without the heavyweight SVG", () => {
  const publicDir = join(process.cwd(), "public");
  const manifest = JSON.parse(readFileSync(join(publicDir, "manifest.json"), "utf8"));
  expect(manifest.start_url).toBe("/chat?source=pwa");
  expect(manifest.scope).toBe("/");
  expect(manifest.display).toBe("standalone");
  expect(manifest.icons).toHaveLength(2);
  for (const size of [192, 512]) {
    const src = `/icon-${size}.png`;
    expect(manifest.icons).toContainEqual({
      src,
      sizes: `${size}x${size}`,
      type: "image/png",
      purpose: "any maskable",
    });
    const image = readFileSync(join(publicDir, src));
    expect(image.subarray(0, 8).toString("hex")).toBe("89504e470d0a1a0a");
    expect(image.readUInt32BE(16)).toBe(size);
    expect(image.readUInt32BE(20)).toBe(size);
    expect(image.length).toBeLessThan(300_000);
  }
});
