import { shotSequence } from "@/components/notebook/viz/counts-chart";
import { detect } from "@/components/notebook/viz/output-views";
import { describe, expect, it } from "vitest";

describe("output detection", () => {
  it("draws each kind of value the right way", () => {
    expect(detect({ "01": 3, "10": 5 }).view).toBe("counts");
    expect(
      detect({ value: -4, evaluations: 150, history: [1, 0, -4] }).view,
    ).toBe("training");
    expect(detect({ values: [0.1, 0.2] }, "Params").view).toBe("params");
    expect(detect([0.5, 1.5], "Params").view).toBe("params");
    expect(detect(["0101", "1010"]).view).toBe("bitstrings");
    expect(detect({ value: 3, signed: false }).view).toBe("scalars");
    expect(detect(-3.0).view).toBe("value");
    expect(detect({ fragment: { ops: [] } }).view).toBe("json");
  });
});

describe("shot replay", () => {
  it("is the run's counts exactly, in a fixed shuffled order", () => {
    const counts = { "00": 5, "11": 3 };
    const seq = shotSequence(counts);
    expect(seq).toHaveLength(8);
    expect(seq.filter((s) => s === "00")).toHaveLength(5);
    expect(shotSequence(counts)).toEqual(seq);
  });
});

describe("dataset values", () => {
  it("shows a Table by its descriptor and a step's statistics side by side", () => {
    const table = {
      $table: 1,
      source: { dataset_id: "ds_1", version: 2 },
      features: ["pc0", "pc1"],
      label: "y",
      classes: ["neg", "pos"],
      split: { train: 0.6, val: 0.2, test: 0.2, stratify: true, seed: 7 },
      counts: { train: 36, val: 12, test: 12 },
      steps: [{ op: "pca" }],
    };
    expect(detect(table).view).toBe("table");
    const stats = {
      step: "pca",
      before: { rows: 36, features: 4 },
      after: { rows: 36, features: 2 },
    };
    expect(detect(stats).view).toBe("step");
    // An ordinary record still reads as scalars.
    expect(detect({ dataset: "ds_1@2", rows: 3 }).view).toBe("scalars");
  });
});

describe("QML values", () => {
  it("shows metrics, models and predictions in their own views", () => {
    expect(
      detect({ task: "classification", rows: 30, accuracy: 0.9, split: "test" })
        .view,
    ).toBe("metrics");
    expect(detect({ task: "regression", rows: 30, mse: 2.1 }).view).toBe(
      "metrics",
    );
    expect(
      detect({ type: "vqc", n: 4, classes: ["a", "b"], thetas: [[0.1]] }).view,
    ).toBe("model");
    expect(detect({ split: "test", rows: 2, labels: ["a", "b"] }).view).toBe(
      "predictions",
    );
  });
});
