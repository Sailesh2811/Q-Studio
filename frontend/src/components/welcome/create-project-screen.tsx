import { type NameStatus, projectsApi } from "@/lib/api/projects";
import { cn } from "@/lib/cn";
import type { ProjectEntry } from "@/types";
import { ArrowLeft, ArrowRight, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { type FleetMood, PixelFleet } from "./pixel-fleet";

/** What the screen is doing, from real state only. */
export type CreatePhase =
  | { phase: "idle" }
  | { phase: "typing" }
  | { phase: "valid" }
  | { phase: "invalid"; reason: string; duplicate?: boolean }
  | { phase: "creating" }
  | { phase: "created"; project: ProjectEntry }
  | { phase: "failed"; message: string };

const DEFAULT_NAME = "My project";

/**
 * Name and create a project. The name is checked as it is typed (length,
 * characters, and whether this account already has a project by that name,
 * asked of the server); an empty name creates "My project". `creating` lasts
 * exactly as long as the real request; success hands the project to
 * `onCreated` (which opens it) and failure shows the server's reason with
 * Retry.
 */
export function CreateProjectScreen({
  onCreate,
  onCreated,
  onBack,
  leaving,
}: {
  onCreate: (name: string) => Promise<ProjectEntry>;
  onCreated: (project: ProjectEntry) => void;
  onBack: () => void;
  leaving: boolean;
}) {
  const [name, setName] = useState("");
  const [phase, setPhase] = useState<CreatePhase>({ phase: "idle" });
  const input = useRef<HTMLInputElement>(null);
  const busy = phase.phase === "creating" || phase.phase === "created";

  // Check the name against the server, debounced; a newer keystroke cancels the older check.
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-check on each edit only
  useEffect(() => {
    if (busy) return;
    const trimmed = name.trim();
    if (!trimmed) {
      setPhase({ phase: "idle" });
      return;
    }
    setPhase({ phase: "typing" });
    const ctl = new AbortController();
    const timer = window.setTimeout(() => {
      projectsApi
        .nameStatus(trimmed, ctl.signal)
        .then((s: NameStatus) =>
          setPhase(
            s.ok
              ? { phase: "valid" }
              : { phase: "invalid", reason: s.reason, duplicate: s.duplicate },
          ),
        )
        .catch((e: Error) => {
          if (e.name !== "AbortError")
            setPhase({
              phase: "invalid",
              reason: `Could not check the name: ${e.message}`,
            });
        });
    }, 250);
    return () => {
      ctl.abort();
      window.clearTimeout(timer);
    };
  }, [name]);

  const submit = async () => {
    if (busy || phase.phase === "invalid") return;
    setPhase({ phase: "creating" });
    try {
      const project = await onCreate(name.trim() || DEFAULT_NAME);
      setPhase({ phase: "created", project });
      onCreated(project);
    } catch (e) {
      setPhase({ phase: "failed", message: (e as Error).message });
    }
  };

  const message =
    phase.phase === "invalid"
      ? phase.reason
      : phase.phase === "failed"
        ? `Couldn't create the project: ${phase.message}`
        : phase.phase === "creating"
          ? "Creating the project…"
          : phase.phase === "created"
            ? `Created ${phase.project.name}. Opening it…`
            : phase.phase === "valid"
              ? "This name is free."
              : phase.phase === "idle"
                ? `Leave it empty to call it “${DEFAULT_NAME}”.`
                : "";

  return (
    <main
      className={cn(
        "relative flex h-full w-full flex-col items-center justify-center gap-6 overflow-hidden bg-background px-4 transition-opacity duration-300 ease-shell",
        leaving ? "opacity-0" : "opacity-100",
      )}
    >
      <PixelFleet mood={fleetMood(phase)} sparks={name.length} />
      <form
        className="relative flex w-full max-w-md flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h1 className="text-center text-heading-2 text-foreground">
          Name your project
        </h1>
        <div className="flex items-center gap-2 rounded-lg border border-divider bg-panel p-1.5 focus-within:ring-1 focus-within:ring-ring">
          <input
            ref={input}
            // biome-ignore lint/a11y/noAutofocus: the screen's only field
            autoFocus
            aria-label="Project name"
            aria-describedby="create-project-status"
            aria-invalid={phase.phase === "invalid"}
            placeholder={DEFAULT_NAME}
            value={name}
            disabled={busy}
            maxLength={200}
            onChange={(event) => setName(event.target.value)}
            className="min-w-0 flex-1 bg-transparent px-2 text-body text-foreground placeholder:text-muted-foreground focus:outline-none"
          />
          <button
            type="submit"
            disabled={busy || phase.phase === "invalid"}
            aria-label="Create project"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-foreground text-background transition-opacity disabled:opacity-30 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            {phase.phase === "creating" ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            )}
          </button>
        </div>
        <p
          id="create-project-status"
          role={phase.phase === "failed" ? "alert" : "status"}
          aria-live={phase.phase === "failed" ? "assertive" : "polite"}
          className={cn(
            "min-h-5 text-center text-body-sm",
            phase.phase === "invalid" || phase.phase === "failed"
              ? "text-foreground"
              : "text-muted-foreground",
          )}
        >
          {message}
          {phase.phase === "failed" ? (
            <>
              {" "}
              <button
                type="button"
                onClick={() => void submit()}
                className="underline underline-offset-2 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                Retry
              </button>
            </>
          ) : null}
        </p>
        <button
          type="button"
          onClick={onBack}
          disabled={busy}
          className="mx-auto flex items-center gap-1 text-body-sm text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" /> Back
        </button>
      </form>
    </main>
  );
}

/** What the fleet behind the form does, from the same real phase as the form. */
function fleetMood(phase: CreatePhase): FleetMood {
  switch (phase.phase) {
    case "valid":
      return "valid";
    case "invalid":
    case "failed":
      return "invalid";
    case "creating":
    case "created":
      return "launch";
    case "typing":
      return "typing";
    default:
      return "idle";
  }
}
