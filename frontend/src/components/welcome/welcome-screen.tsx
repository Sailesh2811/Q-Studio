import { QauliumLogo } from "@/components/ui/qaulium-logo";
import type { Account } from "@/hooks/use-account";
import type { ProjectsStatus } from "@/hooks/use-studio-session";
import { cn } from "@/lib/cn";
import { exactTime, timeLabel } from "@/lib/time-label";
import type { ProjectEntry } from "@/types";
import { ProjectTrashDialog } from "@/components/studio/project-trash-dialog";
import { projectsApi } from "@/lib/api/projects";
import type { WorkflowDoc } from "@/lib/workflow-file";
import { BookOpen, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { StartTemplates } from "./start-templates";


/** The docs site: the copy the web server serves at /docs/. */
export const DOCS_URL = "/docs/";

/**
 * The front door: the wordmark and Create new project and, only
 * when the account really has projects, a short list of the recent ones.
 */
export function WelcomeScreen({
  projects,
  status,
  account,
  onCreateProject,
  onOpenProject,
  onRetry,
  onRestored,
  onUseTemplate,
  leaving,
}: {
  projects: ProjectEntry[];
  status: ProjectsStatus;
  account: Account;
  onCreateProject: () => void;
  onOpenProject: (id: string) => void;
  onRetry: () => void;
  /** A project came back from the Trash. */
  onRestored: () => void;
  /** Make a new project holding this template's workflow, and open it. */
  onUseTemplate?: (doc: WorkflowDoc) => Promise<unknown>;
  leaving: boolean;
}) {
  const [opening, setOpening] = useState<string | null>(null);
  const [openError, setOpenError] = useState<string | null>(null);
  const signedOut = account.status === "signed-out";
  const recent = projects.slice(0, 5);
  // Deleted projects, only to offer the Trash when it holds something.
  const [trashed, setTrashed] = useState(0);
  const [trashOpen, setTrashOpen] = useState(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read when the list changes
  useEffect(() => {
    if (signedOut) return;
    let live = true;
    projectsApi
      .list(true)
      .then((rows) => live && setTrashed(rows.length))
      .catch(() => live && setTrashed(0));
    return () => {
      live = false;
    };
  }, [signedOut, projects]);
  const openTemplate = (doc: WorkflowDoc) => {
    if (!onUseTemplate || opening) return;
    setOpening((doc as { id?: string }).id ?? doc.name);
    setOpenError(null);
    onUseTemplate(doc).catch((e: Error) => {
      setOpening(null);
      setOpenError(`Could not create the project: ${e.message}`);
    });
  };

  const actions = signedOut ? null : (
    <div className="flex flex-wrap gap-2">
      <button
        type="button"
        onClick={onCreateProject}
        className="flex h-10 items-center gap-2 rounded-lg bg-foreground px-4 text-body font-medium text-background transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
      >
        <Plus className="h-4 w-4" aria-hidden="true" />
        Create new project
      </button>
    </div>
  );

  const loadError =
    !signedOut && status.state === "error" ? (
      <p
        role="alert"
        className="m-0 max-w-sm text-body-sm text-muted-foreground"
      >
        Could not load your projects: {status.message}{" "}
        <button
          type="button"
          onClick={onRetry}
          className="underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Retry
        </button>
      </p>
    ) : null;

  const recentList =
    !signedOut && recent.length > 0 ? (
      <nav
        aria-labelledby="recent-heading"
        className="w-full max-w-[440px] rounded-xl bg-panel/50 p-2"
      >
        <h2
          id="recent-heading"
          className="m-0 px-2 pb-1 pt-1.5 text-body-sm font-medium text-muted-foreground"
        >
          Recent projects
        </h2>
        <ul className="flex flex-col">
          {recent.map((project) => (
            <li key={project.id}>
              <button
                type="button"
                onClick={() => onOpenProject(project.id)}
                className="flex w-full items-center justify-between gap-4 rounded-md px-2 py-2 text-left text-body-sm text-foreground transition-colors hover:bg-panel focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <span className="min-w-0 truncate" title={project.name}>
                  {project.name}
                </span>
                <span
                  className="shrink-0 text-caption text-faint"
                  title={exactTime(project.updatedAt)}
                >
                  {timeLabel(project.updatedAt)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </nav>
    ) : null;

  const footer = (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-caption text-faint">
      {!signedOut && trashed > 0 ? (
        <button
          type="button"
          data-control="welcome-trash"
          onClick={() => setTrashOpen(true)}
          className="flex items-center gap-1.5 underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <Trash2 className="h-3 w-3" aria-hidden="true" />
          Deleted projects ({trashed})
        </button>
      ) : null}
      <a
        href={DOCS_URL}
        target="_blank"
        rel="noopener noreferrer"
        className="flex items-center gap-1.5 underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <BookOpen className="h-3 w-3" aria-hidden="true" />
        Documentation
      </a>
    </div>
  );

  const title = (
    <div>
      <h1 className="m-0">
        <QauliumLogo className="font-chivo text-[40px] font-semibold leading-[1.05] tracking-[-0.02em] sm:text-[48px]" />
      </h1>
      <p className="mt-3 max-w-[40ch] text-body text-muted-foreground">
        Build, run and compare quantum and AI workflows, from simulators to real
        devices.
      </p>
    </div>
  );

  // One home layout (Phase 2.5, answer Q4): working examples first. The plain layout below remains only
  // for a screen without templates to open (signed out); there is no setting to choose between them.
  const start = !signedOut && !!onUseTemplate;

  return (
    <main
      className={cn(
        "custom-scroll flex h-full w-full overflow-y-auto bg-background transition-opacity duration-300 ease-shell",
        leaving ? "opacity-0" : "opacity-100",
      )}
    >
      {start ? (
        <div className="mx-auto flex w-full max-w-[1180px] flex-col gap-10 px-4 py-10 sm:px-6 md:px-10">
          <header className="flex flex-col gap-6">
            {title}
            {actions}
            {loadError}
          </header>
          {openError ? (
            <p role="alert" className="m-0 text-body-sm text-status-error">
              {openError}
            </p>
          ) : null}
          <StartTemplates onUse={openTemplate} busy={opening} />
          <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
            {recentList}
            {footer}
          </div>
        </div>
      ) : (
        <div className="m-auto flex w-full max-w-[440px] flex-col gap-8 px-6 py-12 md:px-0">
          {title}
          {actions}
          {loadError}
          {recentList}
          {footer}
        </div>
      )}
      <ProjectTrashDialog
        open={trashOpen}
        onOpenChange={setTrashOpen}
        onRestored={onRestored}
      />
    </main>
  );
}
