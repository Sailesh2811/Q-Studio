import { NODE_CATALOG } from "@/data/node-catalog";
import { TEMPLATES } from "@/data/templates";
import { templateFlow } from "@/data/workflows";
import { toQStudioGraph } from "@/lib/qstudio-graph";
import {
  LEGACY_SESSION_KEY,
  PROJECTS_KEY,
  WorkflowFileError,
  fileNameFor,
  fromWorkflowDoc,
  loadProjects,
  loadSession,
  parseWorkflowFile,
  saveProject,
  saveSession,
  sessionKey,
  toWorkflowDoc,
} from "@/lib/workflow-file";
import { describe, expect, it } from "vitest";

function seed(id: string) {
  const flow = templateFlow(id);
  if (!flow) throw new Error(`no template ${id}`);
  return flow;
}

function memoryStorage() {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
  };
}

describe("workflow files", () => {
  it.each(TEMPLATES.map((t) => t.id))(
    "round-trips the %s template through a file",
    (id) => {
      const state = seed(id);
      const text = JSON.stringify(toWorkflowDoc(state, id, "desc"));
      const back = parseWorkflowFile(text);
      expect(back.name).toBe(id);
      expect(back.description).toBe("desc");
      expect(back.droppedEdges).toBe(0);
      // Same backend graph (so the same IR hash) and the same layout.
      expect(toQStudioGraph(back.state.nodes, back.state.edges, id)).toEqual(
        toQStudioGraph(state.nodes, state.edges, id),
      );
      expect(back.state.nodes.map((n) => n.position)).toEqual(
        state.nodes.map((n) => ({
          x: Math.round(n.position.x),
          y: Math.round(n.position.y),
        })),
      );
    },
  );

  it("keeps the workflow's and the nodes' compile choices", () => {
    const state = seed("grover-search");
    const first = state.nodes[0];
    const withNode = {
      ...state,
      nodes: [
        {
          ...first,
          data: {
            ...first.data,
            compile: { compiler: "qiskit", optimization_level: 3 },
          },
        },
        ...state.nodes.slice(1),
      ],
    };
    const choice = { compiler: "pytket", optimization_level: 2 };
    const doc = toWorkflowDoc(withNode, "g", "", new Date(0), choice);
    expect(doc.graph.compile).toEqual(choice);
    expect(doc.graph.nodes[0].compile).toEqual({
      compiler: "qiskit",
      optimization_level: 3,
    });
    const back = fromWorkflowDoc(JSON.parse(JSON.stringify(doc)));
    expect(back.compile).toEqual(choice);
    expect(
      toQStudioGraph(
        back.state.nodes,
        back.state.edges,
        "g",
        undefined,
        back.compile,
      ),
    ).toEqual(doc.graph);
    // No choice: no compile section at all (the graph hash is unchanged).
    expect("compile" in toWorkflowDoc(state, "g").graph).toBe(false);
  });

  it("keeps composite inner graphs and their positions", () => {
    const state = seed("shor-nested");
    const back = parseWorkflowFile(JSON.stringify(toWorkflowDoc(state, "s")));
    const composites = back.state.nodes.filter(
      (n) => (n.data as { definition: string }).definition === "qs.composite",
    );
    expect(composites.length).toBeGreaterThan(0);
    expect(composites.map((n) => n.data)).toEqual(
      state.nodes
        .filter(
          (n) =>
            (n.data as { definition: string }).definition === "qs.composite",
        )
        .map((n) => n.data),
    );
  });

  it("opens a bare qstudio-graph/v0.1 document on a grid", () => {
    const graph = toQStudioGraph(seed("grover-search").nodes, [], "g");
    const back = fromWorkflowDoc(graph);
    expect(back.state.nodes).toHaveLength(graph.nodes.length);
    expect(back.state.nodes[0].position).toEqual({ x: 80, y: 80 });
  });

  it.each([
    ["not json", "{", /valid JSON/],
    ["wrong format", JSON.stringify({ format: "x" }), /Unknown format/],
    [
      "unknown node type",
      JSON.stringify({
        schema: "qstudio-graph/v0.1",
        nodes: [{ id: "a", type: "warp_drive", params: {} }],
        edges: [],
      }),
      /unknown type "warp_drive"/,
    ],
    [
      "dangling edge",
      JSON.stringify({
        schema: "qstudio-graph/v0.1",
        nodes: [{ id: "a", type: "qft", params: {} }],
        edges: [
          { source: "a", sourcePort: "out", target: "b", targetPort: "in" },
        ],
      }),
      /missing node "b"/,
    ],
    [
      "duplicate id",
      JSON.stringify({
        schema: "qstudio-graph/v0.1",
        nodes: [
          { id: "a", type: "qft", params: {} },
          { id: "a", type: "qft", params: {} },
        ],
        edges: [],
      }),
      /Duplicate node id/,
    ],
  ])("rejects %s", (_label, text, message) => {
    expect(() => parseWorkflowFile(text)).toThrow(WorkflowFileError);
    expect(() => parseWorkflowFile(text)).toThrow(message);
  });

  it("keeps edge modifiers and qubit maps through a file", () => {
    const state = seed("qpe-t-gate");
    state.edges = state.edges.map((e) =>
      e.targetHandle === "unitary"
        ? { ...e, data: { modifiers: { inv: true, power: 2 } } }
        : e,
    );
    const back = parseWorkflowFile(JSON.stringify(toWorkflowDoc(state, "q")));
    const invoke = back.state.edges.find((e) => e.targetHandle === "unitary");
    expect(invoke?.data).toEqual({ modifiers: { inv: true, power: 2 } });
    const doc = toWorkflowDoc(state, "q");
    expect(doc.graph.schema).toBe("qstudio-graph/v0.3");
  });

  it("names files from the workflow name", () => {
    expect(fileNameFor("Shor (N=15)")).toBe("shor-n-15.qstudio.json");
    expect(fileNameFor("!!!")).toBe("workflow.qstudio.json");
  });
});

const A_WORKFLOW = { id: "grover-search", name: "Grover", description: "" };

describe("autosave", () => {
  it("saves and loads a project's session", () => {
    const storage = memoryStorage();
    const doc = toWorkflowDoc(seed("grover-search"), "Grover");
    expect(
      saveSession(storage, "p1", {
        workflows: [A_WORKFLOW],
        docs: { g: doc },
      }),
    ).toBe(true);
    const back = loadSession(storage, "p1");
    expect(back?.workflows).toEqual([A_WORKFLOW]);
    expect(back?.docs.g).toEqual(doc);
    expect(loadSession(storage, "p2")).toBeNull();
  });

  it("ignores corrupt or foreign storage", () => {
    const storage = memoryStorage();
    storage.data.set(sessionKey("p1"), "{not json");
    expect(loadSession(storage, "p1")).toBeNull();
    storage.data.set(sessionKey("p1"), JSON.stringify({ format: "other" }));
    expect(loadSession(storage, "p1")).toBeNull();
    expect(loadSession(undefined, "p1")).toBeNull();
    storage.data.set(PROJECTS_KEY, "[{}, 3]");
    expect(loadProjects(storage)).toEqual([]);
  });

  it("reports a refused write instead of throwing", () => {
    const refusing = {
      getItem: () => null,
      setItem: () => {
        throw new DOMException("full", "QuotaExceededError");
      },
    };
    expect(saveSession(refusing, "p", { workflows: [], docs: {} })).toBe(false);
  });

  it("lists projects most recent first", () => {
    const storage = memoryStorage();
    saveProject(storage, {
      id: "a",
      name: "A",
      updatedAt: "2026-01-01T00:00:00Z",
    });
    saveProject(storage, {
      id: "b",
      name: "B",
      updatedAt: "2026-02-01T00:00:00Z",
    });
    saveProject(storage, {
      id: "a",
      name: "A2",
      updatedAt: "2026-03-01T00:00:00Z",
    });
    expect(loadProjects(storage).map((p) => p.name)).toEqual(["A2", "B"]);
  });

  it("adopts a session saved by the single-project build", () => {
    const storage = memoryStorage();
    const legacy = { format: "qstudio-store/v1", workflows: [], docs: {} };
    storage.data.set(LEGACY_SESSION_KEY, JSON.stringify(legacy));
    const [project] = loadProjects(storage);
    expect(project.name).toBe("My project");
    expect(loadSession(storage, project.id)).toEqual({
      workflows: [],
      docs: {},
    });
  });
});

describe("nothing fake", () => {
  it("every catalogue node is a backend node", () => {
    for (const node of NODE_CATALOG) expect(node.backendType).toBeTruthy();
  });

  it("every template has a graph of catalogue nodes", () => {
    for (const { id } of TEMPLATES) {
      const flow = seed(id);
      expect(flow.nodes.length).toBeGreaterThan(0);
      for (const node of flow.nodes) {
        const def = NODE_CATALOG.find(
          (d) => d.id === (node.data as { definition: string }).definition,
        );
        expect(def, `${id}/${node.id}`).toBeDefined();
      }
    }
  });

  it("template files are saved workflows with layouts", () => {
    for (const { id, doc } of TEMPLATES) {
      expect(doc.format, id).toBe("qstudio-workflow/v1");
      expect(doc.graph.schema, id).toBe("qstudio-graph/v0.2");
      for (const n of doc.graph.nodes)
        expect(doc.layout[n.id], `${id}/${n.id}`).toBeDefined();
    }
  });
});
