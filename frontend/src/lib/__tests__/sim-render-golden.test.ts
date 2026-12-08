import {
  DEFAULT_THEME,
  renderTestScene,
  renderVolumeScene,
  swapTheme,
  orbitTestScenes,
  testScenes,
  volumeTestScenes,
} from "@qstudio/q-sim-render";
import { beforeAll, describe, expect, it } from "vitest";

/**
 * Golden images of the CPU reference renderer (PLAN.md §14): one PNG per test
 * scene and theme, compared byte for byte. To accept a deliberate change,
 * run with UPDATE_SIM_GOLDENS=1 and review the new images before committing.
 */

type Fs = {
  existsSync(p: URL): boolean;
  readFileSync(p: URL): Uint8Array;
  writeFileSync(p: URL, data: Uint8Array): void;
  mkdirSync(p: URL, o: { recursive: boolean }): void;
};

const DIR = new URL(
  "../../../../packages/q-sim-render/golden/",
  import.meta.url,
);
const THEMES = { day: DEFAULT_THEME, night: swapTheme(DEFAULT_THEME) };
const update =
  (globalThis as { process?: { env: Record<string, string | undefined> } })
    .process?.env.UPDATE_SIM_GOLDENS === "1";

const same = (a: Uint8Array, b: Uint8Array) =>
  a.length === b.length && a.every((v, k) => v === b[k]);

let fs: Fs;
beforeAll(async () => {
  // Node's fs without Node's types (the app's tsconfig has none): a test-only import.
  const name = "node:fs";
  fs = await import(/* @vite-ignore */ name);
});

describe("q-sim-render golden images (CPU reference)", () => {
  const scenes = testScenes();
  it("has six scenes", () => expect(scenes).toHaveLength(6));
  for (const s of scenes)
    for (const [theme, t] of Object.entries(THEMES))
      it(`${s.name} (${theme})`, () => {
        const { tones, png } = renderTestScene(s, t);
        const file = new URL(`${s.name}.${theme}.png`, DIR);
        if (update) {
          fs.mkdirSync(DIR, { recursive: true });
          fs.writeFileSync(file, png);
        }
        expect(fs.existsSync(file), `missing golden ${file}`).toBe(true);
        expect(same(png, fs.readFileSync(file))).toBe(true);
        if (s.overlay.mode === "dither")
          expect(tones.every((x) => x === 0 || x === 255)).toBe(true);
        // the same input renders the same bytes
        expect(same(renderTestScene(s, t).png, png)).toBe(true);
      });
});

describe("q-sim-render golden images, 3D view (CPU reference, Phase 2.1)", () => {
  const scenes = [...volumeTestScenes(), ...orbitTestScenes()];
  it("has three isometric and three orbit scenes", () =>
    expect(scenes).toHaveLength(6));
  for (const s of scenes)
    for (const [theme, t] of Object.entries(THEMES))
      it(`${s.name} (${theme})`, () => {
        const { tones, png } = renderVolumeScene(s, t);
        const file = new URL(`${s.name}.${theme}.png`, DIR);
        if (update) {
          fs.mkdirSync(DIR, { recursive: true });
          fs.writeFileSync(file, png);
        }
        expect(fs.existsSync(file), `missing golden ${file}`).toBe(true);
        expect(same(png, fs.readFileSync(file))).toBe(true);
        if (s.mode === "dither")
          expect(tones.every((x) => x === 0 || x === 255)).toBe(true);
        // something is drawn: blocks and the field
        expect(tones.some((x) => x !== 0)).toBe(true);
        expect(same(renderVolumeScene(s, t).png, png)).toBe(true);
      });
});
