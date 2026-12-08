// @vitest-environment jsdom
import { OverlayGrip } from "@/components/ui/overlay-grip";
import { useDraggableOverlay } from "@/hooks/use-draggable-overlay";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const KEY = "qstudio.overlay.testPill";

function Demo({
  onClick,
  bounded = false,
}: {
  onClick: () => void;
  bounded?: boolean;
}) {
  const boundsRef = useRef<HTMLDivElement>(null);
  const drag = useDraggableOverlay({ storageKey: KEY, boundsRef });
  return (
    <div
      ref={(el) => {
        boundsRef.current = el;
        if (el && bounded) {
          el.getBoundingClientRect = () =>
            ({
              left: 0,
              top: 0,
              right: 200,
              bottom: 100,
              width: 200,
              height: 100,
            }) as DOMRect;
        }
      }}
    >
      <div
        data-testid="pill"
        ref={(el) => {
          drag.elRef.current = el;
          if (el && bounded) {
            el.getBoundingClientRect = () =>
              ({
                left: 80 + drag.offset.x,
                top: 40 + drag.offset.y,
                right: 140 + drag.offset.x,
                bottom: 60 + drag.offset.y,
                width: 60,
                height: 20,
              }) as DOMRect;
          }
        }}
        {...drag.bind}
      >
        <OverlayGrip
          label="demo pill"
          dragging={drag.dragging}
          onReset={drag.reset}
          onNudge={drag.nudge}
        />
        <button type="button" onClick={onClick}>
          Action
        </button>
      </div>
    </div>
  );
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(cleanup);

describe("useDraggableOverlay", () => {
  it("passes normal clicks through without moving", () => {
    const onClick = vi.fn();
    render(<Demo onClick={onClick} />);
    const btn = screen.getByRole("button", { name: "Action" });

    fireEvent.pointerDown(btn, { button: 0, clientX: 10, clientY: 10 });
    fireEvent.pointerMove(window, { clientX: 11, clientY: 11 });
    fireEvent.pointerUp(window, { clientX: 11, clientY: 11 });
    fireEvent.click(btn);

    expect(onClick).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("pill").style.transform).toBe("");
  });

  it("moves the pill on drag, persists to localStorage, and suppresses the trailing click", () => {
    const onClick = vi.fn();
    render(<Demo onClick={onClick} />);
    const pill = screen.getByTestId("pill");
    const btn = screen.getByRole("button", { name: "Action" });

    fireEvent.pointerDown(btn, { button: 0, clientX: 20, clientY: 20 });
    fireEvent.pointerMove(window, { clientX: 60, clientY: 45 });
    fireEvent.pointerUp(window, { clientX: 60, clientY: 45 });
    fireEvent.click(btn);

    expect(onClick).not.toHaveBeenCalled();
    expect(pill.style.transform).toBe("translate3d(40px, 25px, 0)");
    expect(JSON.parse(localStorage.getItem(KEY) ?? "{}")).toEqual({
      x: 40,
      y: 25,
    });
  });

  it("clamps inside bounds and supports keyboard nudge and double-click reset", () => {
    render(<Demo onClick={() => {}} bounded />);
    const pill = screen.getByTestId("pill");
    const grip = screen.getByRole("button", { name: "Move demo pill" });

    fireEvent.pointerDown(grip, { button: 0, clientX: 100, clientY: 50 });
    fireEvent.pointerMove(window, { clientX: 500, clientY: 500 });
    fireEvent.pointerUp(window, { clientX: 500, clientY: 500 });

    // Natural right=140, bottom=60 inside 200x100 with 4px padding => maxX=56, maxY=36.
    expect(pill.style.transform).toBe("translate3d(56px, 36px, 0)");

    fireEvent.doubleClick(grip);
    expect(pill.style.transform).toBe("");
    expect(localStorage.getItem(KEY)).toBeNull();

    fireEvent.keyDown(grip, { key: "ArrowLeft" });
    expect(pill.style.transform).toBe("translate3d(-8px, 0px, 0)");

    fireEvent.keyDown(grip, { key: "0" });
    expect(pill.style.transform).toBe("");
  });
});
