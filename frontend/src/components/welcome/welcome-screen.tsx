import { QauliumLogo } from "@/components/ui/qaulium-logo";
import type { Account } from "@/hooks/use-account";
import type { ProjectsStatus } from "@/hooks/use-studio-session";
import { cn } from "@/lib/cn";
import { exactTime, timeLabel } from "@/lib/time-label";
import {
  type WorkflowDoc,
  WorkflowFileError,
  parseWorkflowFile,
} from "@/lib/workflow-file";
import type { ProjectEntry } from "@/types";
import {
  BookOpen,
  Compass,
  FolderOpen,
  Lightbulb,
  Play,
  Plus,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ChoiceList, ChoiceRow } from "./choice-row";
import { SignInPanel } from "./sign-in-panel";
import { StartTemplates } from "./start-templates";
import { DOCS_URL, type ThemeControl, WelcomeSidebar } from "./welcome-sidebar";

export { DOCS_URL };

/** The guide pages worth a first visit, in the order a newcomer reads them. */
const LEARN = [
  {
    icon: Compass,
    label: "Take the tour",
    detail: "Every screen, in the order you meet it.",
    page: "tour",
  },
  {
    icon: Lightbulb,
    label: "Getting started",
    detail: "A project, an example, a first run.",
    page: "getting-started",
  },
  {
    icon: BookOpen,
    label: "Concepts",
    detail: "Ports, blocks, stages and backends, defined.",
    page: "concepts",
  },
] as const;

/**
 * The front door, in three columns: who you are and where to go (left); the sign-in choice, then
 * Start and your recent projects (middle); the shipped examples as a sheet of their own graphs
 * (right). Until the sign-in choice is made the middle shows only that choice; an example picked
 * before it opens as soon as the choice is made.
 */
export function WelcomeScreen({
  projects,
  status,
  account,
  theme,
  onCreateProject,
  onOpenProject,
  onRetry,
  onRestored,
  onUseTemplate,
  onOpenFile,
  leaving,
}: {
  projects: ProjectEntry[];
  status: ProjectsStatus;
  account: Account;
  theme?: ThemeControl;
  onCreateProject: () => void;
  onOpenProject: (id: string) => void;
  onRetry: () => void;
  /** A project came back from the Trash. */
  onRestored: () => void;
  /** Make a new project holding this template's workflow, and open it. */
  onUseTemplate?: (doc: WorkflowDoc) => Promise<unknown>;
  /** Add a workflow read from a file to the latest project (or a new one), and open it. */
  onOpenFile?: (doc: WorkflowDoc) => void;
  leaving: boolean;
}) {
  const [opening, setOpening] = useState<string | null>(null);
  const [openError, setOpenError] = useState<string | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  // An example picked before the sign-in choice: it opens right after.
  const [pending, setPending] = useState<{
    title: string;
    doc: WorkflowDoc;
    id: string;
  } | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const signedIn = account.status === "signed-in";
  const asking =
    account.status === "signed-out" || account.status === "offline";
  const recent = projects.slice(0, 8);
  const latest = projects[0];

  const openTemplate = (doc: WorkflowDoc, id: string) => {
    if (!onUseTemplate || opening) return;
    if (!signedIn) {
      setPending({ title: doc.name, doc, id });
      return;
    }
    setOpening(id);
    setOpenError(null);
    onUseTemplate(doc).catch((e: Error) => {
      setOpening(null);
      setOpenError(`Could not create the project: ${e.message}`);
    });
  };

  // biome-ignore lint/correctness/useExhaustiveDependencies: runs when the sign-in choice is made
  useEffect(() => {
    if (!signedIn || !pending) return;
    const { doc, id } = pending;
    setPending(null);
    openTemplate(doc, id);
  }, [signedIn, pending]);

  const openFile = async (file: File) => {
    setFileError(null);
    try {
      const text = await file.text();
      const parsed = parseWorkflowFile(text);
      const raw = JSON.parse(text) as WorkflowDoc;
      const name = parsed.name || file.name.replace(/(\.qstudio)?\.json$/i, "");
      onOpenFile?.({ ...raw, name });
    } catch (e) {
      setFileError(
        e instanceof WorkflowFileError
          ? `Could not open ${file.name}: ${e.message}`
          : `Could not open ${file.name}: ${(e as Error).message}`,
      );
    }
  };

  const title = (
    <div>
      <h1 className="m-0">
        <QauliumLogo className="font-chivo text-[40px] font-semibold leading-[1.05] tracking-[-0.02em] sm:text-[44px]" />
      </h1>
      <p className="mt-3 max-w-[40ch] text-body text-muted-foreground">
        Build, run and compare quantum and AI workflows, from simulators to real
        devices.
      </p>
    </div>
  );

  const loadError =
    signedIn && status.state === "error" ? (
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

  const start = (
    <section aria-labelledby="start-heading" className="flex flex-col gap-3">
      <h2
        id="start-heading"
        className="m-0 text-title font-semibold text-foreground"
      >
        Start
      </h2>
      <ChoiceList>
        <ChoiceRow
          icon={Plus}
          label="New project"
          detail="Name it, then build on the canvas or from an example."
          onClick={onCreateProject}
        />
        {latest ? (
          <ChoiceRow
            icon={Play}
            label={`Resume ${latest.name}`}
            detail={`Last edited ${timeLabel(latest.updatedAt)}`}
            title={exactTime(latest.updatedAt)}
            onClick={() => onOpenProject(latest.id)}
          />
        ) : null}
        {onOpenFile ? (
          <ChoiceRow
            icon={FolderOpen}
            label="Open a workflow file…"
            detail="A .qstudio.json file that Save wrote. It joins your latest project, or a new one."
            onClick={() => fileInput.current?.click()}
          />
        ) : null}
      </ChoiceList>
      {onOpenFile ? (
        <input
          ref={fileInput}
          type="file"
          accept=".json,application/json"
          className="hidden"
          aria-label="Workflow file"
          onChange={(event) => {
            const chosen = event.target.files?.[0];
            event.target.value = "";
            if (chosen) void openFile(chosen);
          }}
        />
      ) : null}
      {fileError ? (
        <p role="alert" className="m-0 text-body-sm text-status-error">
          {fileError}
        </p>
      ) : null}
      {openError ? (
        <p role="alert" className="m-0 text-body-sm text-status-error">
          {openError}
        </p>
      ) : null}
    </section>
  );

  const recentList =
    signedIn && recent.length > 0 ? (
      <nav aria-labelledby="recent-heading" className="flex flex-col gap-2">
        <h2
          id="recent-heading"
          className="m-0 text-title font-semibold text-foreground"
        >
          Recent projects
        </h2>
        <ul className="m-0 flex list-none flex-col p-0">
          {recent.map((project) => (
            <li key={project.id}>
              <button
                type="button"
                onClick={() => onOpenProject(project.id)}
                className="flex w-full items-center justify-between gap-4 rounded-md px-2 py-1.5 text-left text-body-sm text-foreground transition-colors hover:bg-panel focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <span className="min-w-0 truncate" title={project.name}>
                  {project.name}
                </span>
                <span className="flex shrink-0 items-center gap-3 text-caption text-faint">
                  {project.workflows !== undefined ? (
                    <span>
                      {project.workflows}{" "}
                      {project.workflows === 1 ? "workflow" : "workflows"}
                    </span>
                  ) : null}
                  <span title={exactTime(project.updatedAt)}>
                    {timeLabel(project.updatedAt)}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </nav>
    ) : signedIn && status.state === "loading" ? (
      <p className="m-0 text-caption text-faint">Reading your projects…</p>
    ) : null;

  const learn = (
    <nav aria-labelledby="learn-heading" className="flex flex-col gap-2">
      <h2
        id="learn-heading"
        className="m-0 text-title font-semibold text-foreground"
      >
        Learn
      </h2>
      <ul className="m-0 flex list-none flex-col p-0">
        {LEARN.map(({ icon: Icon, label, detail, page }) => (
          <li key={page}>
            <a
              href={`${DOCS_URL}guide/${page}`}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-3 rounded-md px-2 py-1.5 text-body-sm text-foreground no-underline transition-colors hover:bg-panel focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <Icon
                className="h-4 w-4 shrink-0 text-muted-foreground"
                strokeWidth={1.5}
                aria-hidden="true"
              />
              <span className="min-w-0 truncate">{label}</span>
              <span className="min-w-0 flex-1 truncate text-caption text-faint">
                {detail}
              </span>
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );

  return (
    <main
      className={cn(
        "custom-scroll h-full w-full overflow-y-auto bg-background transition-opacity duration-300 ease-shell xl:overflow-hidden",
        leaving ? "opacity-0" : "opacity-100",
      )}
    >
      <div className="grid min-h-full w-full grid-cols-1 xl:h-full xl:grid-cols-[232px_minmax(0,1fr)_minmax(420px,540px)]">
        <WelcomeSidebar
          account={account}
          theme={theme}
          projects={projects}
          onRestored={onRestored}
          className="xl:h-full xl:overflow-y-auto"
        />

        <section
          aria-label="Sign in, start and recent projects"
          className="custom-scroll flex flex-col px-6 py-10 md:px-10 xl:h-full xl:overflow-y-auto"
        >
          <div className="flex w-full max-w-[520px] flex-col gap-8">
            {title}
            {asking ? (
              <SignInPanel
                account={account}
                pending={pending?.title ?? null}
                onRetry={account.refresh}
              />
            ) : signedIn ? (
              <div className="flex flex-col gap-8 animate-rise-in">
                {start}
                {loadError}
                {recentList}
                {learn}
              </div>
            ) : null}
          </div>
        </section>

        <aside
          aria-label="Working examples"
          className="custom-scroll px-6 pb-10 md:px-10 xl:h-full xl:overflow-y-auto xl:py-10 xl:pl-2 xl:pr-8"
        >
          <StartTemplates onUse={openTemplate} busy={opening} />
        </aside>
      </div>
    </main>
  );
}
