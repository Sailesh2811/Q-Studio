// @vitest-environment jsdom
import { useCellSources } from "@/hooks/use-cell-sources";
import { api } from "@/lib/api/client";
import type { NodeCell } from "@/lib/notebook/cells";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const cell = () =>
  ({
    kind: "node",
    path: "grover-1",
    id: "grover-1",
    type: "grover",
    label: "Grover Search",
    node: { id: "grover-1", data: { params: { n: 3 } } },
    inputs: [],
    outputs: [],
  }) as unknown as NodeCell;

type Answer = Awaited<ReturnType<typeof api.nodeSources>>;

function deferred() {
  let resolve!: (v: Answer) => void;
  const promise = new Promise<Answer>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

afterEach(() => vi.restoreAllMocks());

describe("useCellSources", () => {
  it("a fetch abandoned because the cells changed never caches its failure", async () => {
    const calls: ReturnType<typeof deferred>[] = [];
    vi.spyOn(api, "nodeSources").mockImplementation(() => {
      const d = deferred();
      calls.push(d);
      return d.promise;
    });
    const languages = {};
    const { result, rerender } = renderHook(
      ({ cells }) => useCellSources(cells, languages),
      { initialProps: { cells: [cell()] } },
    );
    // Same content, new arrays: each render abandons the fetch before it.
    rerender({ cells: [cell()] });
    // The first, abandoned fetch answers with no body (as a cancelled read used to).
    await act(async () => calls[0].resolve({} as Answer));
    rerender({ cells: [cell()] });
    await act(async () => calls[1].resolve({} as Answer));
    expect(result.current["grover-1"].status).toBe("loading");
    // The fetch still current answers, and the cell shows its code.
    const last = calls[calls.length - 1];
    await act(async () =>
      last.resolve({ sources: [{ source: "Grover(n=3)" }] }),
    );
    expect(result.current["grover-1"]).toEqual({
      status: "ready",
      text: "Grover(n=3)",
    });
  });
});
