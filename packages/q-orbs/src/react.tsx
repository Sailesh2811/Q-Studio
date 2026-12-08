import { type CSSProperties, useEffect, useRef } from "react";
import { Orb } from "./core/engine";
import type { OrbOutcome, OrbProgress, OrbSize, OrbState } from "./core/types";
import { OUTCOME_LABELS, orbLabel } from "./index";

export type QOrbProps = {
  state: OrbState;
  size?: OrbSize;
  speed?: number;
  paused?: boolean;
  /** Overrides the state's default accessible label. */
  label?: string;
  /** Real progress (optimizing, sweeping). */
  progress?: OrbProgress;
  /** The job ended: settle on a final frame, always shown with its text label. */
  outcome?: OrbOutcome | null;
  /** Show the label as text beside the orb (outcomes always show theirs). */
  showLabel?: boolean;
  reducedMotion?: boolean;
  className?: string;
  style?: CSSProperties;
};

/**
 * `<QOrb state="superposing" size={40} />`: an animated indicator of what the
 * platform is doing. Render it only while that work is actually happening.
 */
export function QOrb({
  state,
  size = 20,
  speed = 1,
  paused = false,
  label,
  progress,
  outcome = null,
  showLabel = false,
  reducedMotion,
  className,
  style,
}: QOrbProps) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const orb = useRef<Orb | null>(null);
  const options = {
    state,
    size,
    speed,
    paused,
    progress,
    outcome,
    reducedMotion,
  };

  // biome-ignore lint/correctness/useExhaustiveDependencies: the orb is created once; changes go through update()
  useEffect(() => {
    if (!canvas.current) return;
    orb.current = new Orb(canvas.current, options);
    return () => {
      orb.current?.destroy();
      orb.current = null;
    };
  }, []);

  useEffect(() => {
    orb.current?.update(options);
  });

  const text = outcome
    ? `${OUTCOME_LABELS[outcome]}${label ? `: ${label}` : ""}`
    : (label ?? orbLabel(state));
  return (
    <span
      className={className}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: size === 20 ? 6 : 8,
        ...style,
      }}
      data-orb-state={outcome ? `${state}:${outcome}` : state}
    >
      <canvas
        ref={canvas}
        role="img"
        aria-label={text}
        width={size}
        height={size}
        style={{ width: size, height: size, flex: "none" }}
      />
      {showLabel || outcome ? <span>{text}</span> : null}
    </span>
  );
}
