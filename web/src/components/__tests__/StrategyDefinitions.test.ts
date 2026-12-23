import fs from "node:fs";
import path from "node:path";

const componentSources = {
  medium: fs.readFileSync(path.join(__dirname, "..", "RecommendationsTable.tsx"), "utf8"),
  short: fs.readFileSync(path.join(__dirname, "..", "ShortSwingsTab.tsx"), "utf8"),
  fast: fs.readFileSync(path.join(__dirname, "..", "FastScannerTab.tsx"), "utf8"),
};

const panels = [
  ["medium", "isMediumGuideOpen", "medium-strategy-definition"],
  ["short", "isGuideOpen", "short-strategy-definition"],
  ["fast", "isGuideOpen", "fast-strategy-definition"],
] as const;

describe("strategy definition foldouts", () => {
  test.each(panels)("%s starts closed and only mounts its guide when opened", (name, state, panelId) => {
    const source = componentSources[name];
    expect(source).toMatch(new RegExp(`const \\[${state},\\s*set\\w+\\] = useState\\(false\\)`));
    expect(source).toMatch(new RegExp(`\\{${state} && \\(`));
    expect(source).toContain(`id="${panelId}"`);
    expect(source).toMatch(new RegExp(`aria-expanded=\\{${state}\\}`));
    expect(/set\w+\([\s\S]{0,20}=> !prev\)/.test(source)).toBe(true);
  });

  test.each(panels)("%s keeps the desktop teaser desktop-only", (name) => {
    const source = componentSources[name];
    expect(source).toMatch(/<p className="hidden md:block[^\"]*">/);
  });

  test("fast scanner keeps the provider delay warning outside the foldout", () => {
    const source = componentSources.fast;
    const warningIndex = source.indexOf("تنبيه: سعر المزود متأخر نحو 15 دقيقة عن البورصة.");
    const panelIndex = source.indexOf("{isGuideOpen && (\n          <div id=\"fast-strategy-definition\"");
    expect(warningIndex).toBeGreaterThan(-1);
    expect(panelIndex).toBeGreaterThan(warningIndex);
    expect(source.slice(warningIndex - 200, warningIndex)).toContain("md:hidden");
  });

  test("short strategy keeps its capital-protection warning outside the foldout", () => {
    const source = componentSources.short;
    const warningIndex = source.indexOf("وقف صارم 4% • حماية رأس المال");
    const panelIndex = source.indexOf("{isGuideOpen && (\n          <div id=\"short-strategy-definition\"");
    expect(warningIndex).toBeGreaterThan(-1);
    expect(panelIndex).toBeGreaterThan(warningIndex);
  });
});
