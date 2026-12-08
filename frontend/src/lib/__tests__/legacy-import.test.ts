import { importLegacyProjects } from "@/lib/legacy-import";
import { describe, expect, it } from "vitest";

function memory(seed: Record<string, unknown>) {
  const data = new Map(
    Object.entries(seed).map(([k, v]) => [k, JSON.stringify(v)]),
  );
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    data,
  };
}

const doc = (name: string) => ({
  format: "qstudio-workflow/v1",
  name,
  description: "",
  savedAt: "",
  graph: { schema: "qstudio-graph/v0.3", name, nodes: [], edges: [] },
  layout: {},
});

const seed = () =>
  memory({
    "qstudio.projects.v1": [
      { id: "p1", name: "Search", updatedAt: "2026-10-20T00:00:00Z" },
    ],
    "qstudio.project.p1.v1": {
      format: "qstudio-store/v1",
      workflows: [
        { id: "wf-1", name: "Mine", description: "" },
        { id: "grover-search", name: "Grover Search", description: "" },
        { id: "shor-15", name: "Shor", description: "", example: true },
      ],
      docs: { "wf-1": doc("Mine"), "grover-search": doc("Grover Search") },
    },
  });

describe("importLegacyProjects", () => {
  it("uploads own workflows, holds edited examples for the user, skips untouched ones", async () => {
    const storage = seed();
    const created: string[] = [];
    const uploaded: string[] = [];
    const api = {
      createProject: async (name: string) => {
        created.push(name);
        return { id: "srv-1", name, created: 0, updated: 0 };
      },
      createWorkflow: async (_pid: string, body: { id: string }) => {
        uploaded.push(body.id);
      },
    };
    const done = await importLegacyProjects(
      "local",
      new Set(["grover-search", "shor-15"]),
      api,
      storage,
    );
    expect(done).toEqual({ projects: 1, workflows: 1, triage: 1 });
    expect(created).toEqual(["Search"]);
    expect(uploaded).toEqual(["wf-1"]);
    const triage = JSON.parse(
      storage.getItem("qstudio.triage.v1:local") ?? "[]",
    );
    expect(triage.map((t: { workflowId: string }) => t.workflowId)).toEqual([
      "grover-search",
    ]);
    // The browser's own copy is never deleted.
    expect(storage.getItem("qstudio.project.p1.v1")).not.toBeNull();
    // Running again does nothing.
    expect(
      await importLegacyProjects("local", new Set(), api, storage),
    ).toEqual({ projects: 0, workflows: 0, triage: 0 });
    expect(uploaded).toEqual(["wf-1"]);
  });

  it("finds a free name when the account already has the project's name", async () => {
    const storage = seed();
    const tried: string[] = [];
    const api = {
      createProject: async (name: string) => {
        tried.push(name);
        if (name === "Search")
          throw Object.assign(new Error("exists"), { status: 409 });
        return { id: "srv-2", name, created: 0, updated: 0 };
      },
      createWorkflow: async () => {},
    };
    await importLegacyProjects("local", new Set(), api, storage);
    expect(tried).toEqual(["Search", "Search (2)"]);
  });
});
