// @vitest-environment jsdom
import { FlowNode } from "@/components/flow/flow-node";
import { KindEdge } from "@/components/flow/kind-edge";
import {
  type NodeActivity,
  NodeActivityContext,
} from "@/components/flow/node-activity";
import { PALETTE_NODES, defaultParams } from "@/data/qstudio-catalog";
import { Position, ReactFlowProvider } from "@xyflow/react";
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// The orb draws on a canvas; here only the node's own classes matter.
vi.mock("@qstudio/q-orbs/react", () => ({
  QOrb: ({ label }: { label?: string }) => <span>{label}</span>,
}));

afterEach(cleanup);

const running: NodeActivity = {
  orb: { state: "superposing", outcome: null, label: "Simulating…" },
  nodes: new Set(["a"]),
};
const ended: NodeActivity = {
  orb: { state: "superposing", outcome: "success", label: "Run succeeded" },
  nodes: new Set(["a"]),
};

function edge(activity: NodeActivity) {
  return render(
    <ReactFlowProvider>
      <NodeActivityContext.Provider value={activity}>
        <svg role="img" aria-label="edges">
          <KindEdge
            id="e"
            source="a"
            target="b"
            sourceX={0}
            sourceY={0}
            targetX={100}
            targetY={40}
            sourcePosition={Position.Right}
            targetPosition={Position.Left}
            data={{ kind: "compose" }}
            selected={false}
            animated={false}
            sourceHandleId={null}
            targetHandleId={null}
            interactionWidth={20}
          />
        </svg>
      </NodeActivityContext.Provider>
    </ReactFlowProvider>,
  );
}

function node(activity: NodeActivity) {
  const def = PALETTE_NODES[0];
  return render(
    <ReactFlowProvider>
      <NodeActivityContext.Provider value={activity}>
        <FlowNode
          id="a"
          type="crystal"
          data={{ definition: def.id, params: defaultParams(def) }}
          selected={false}
          dragging={false}
          draggable
          selectable
          deletable
          isConnectable
          zIndex={0}
          positionAbsoluteX={0}
          positionAbsoluteY={0}
        />
      </NodeActivityContext.Provider>
    </ReactFlowProvider>,
  );
}

describe("the running stage on the canvas", () => {
  it("an edge of the running node carries the travelling dashes, and not once the run ended", () => {
    const { container, unmount } = edge(running);
    expect(container.querySelector(".qs-edge-live")).toBeTruthy();
    unmount();
    expect(edge(ended).container.querySelector(".qs-edge-live")).toBeNull();
  });

  it("the running node's card breathes a ring, and not once the run ended", () => {
    const { container, unmount } = node(running);
    expect(container.querySelector(".qs-node-card.qs-node-live")).toBeTruthy();
    unmount();
    const after = node(ended).container;
    expect(after.querySelector(".qs-node-card")).toBeTruthy();
    expect(after.querySelector(".qs-node-live")).toBeNull();
  });
});
