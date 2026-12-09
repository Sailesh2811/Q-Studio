import { api } from "@/lib/api/client";
import { currentRunId } from "@/lib/run-route";
import { SimulationWindow } from "@/components/simulation/simulation-window";
import { ScenarioBuilderWindow } from "@/components/scenario/scenario-builder-window";
import { TooltipProvider } from "@/components/ui/tooltip";
import { NoticeHost, useNotice } from "@/components/ui/notices";
import type { ProjectSwitch } from "@/components/studio/studio-top-bar";
import { CreateProjectScreen } from "@/components/welcome/create-project-screen";
import { ShareScreen } from "@/components/welcome/share-screen";
import { WelcomeScreen } from "@/components/welcome/welcome-screen";
import { type Account, useAccount } from "@/hooks/use-account";
import { useStudioSession } from "@/hooks/use-studio-session";
import { useTheme } from "@/hooks/use-theme";
import { projectsApi } from "@/lib/api/projects";
import { CommandProvider } from "@/lib/commands";
import type { ThemeChoice } from "@/lib/theme";
import { useWorkspace } from "@/hooks/use-workspace";
import type { WorkflowDoc } from "@/lib/workflow-file";
import type { ProjectEntry } from "@/types";
import { PaneLoading } from "@/components/ui/loading";
import { Suspense, lazy, useEffect, useRef, useState } from "react";
import { FirstRunExtensions } from "@/components/extensions/bundled-extensions";

// The welcome screen loads first; the studio loads when it opens.
const StudioShell = lazy(() =>
  import("@/components/studio/studio-shell").then((m) => ({
    default: m.StudioShell,
  })),
);

/** The share token in the address (?share=…), if the page was opened from a link. */
function shareTokenFromUrl(): string | null {
  try {
    return new URLSearchParams(window.location.search).get("share");
  } catch {
    return null;
  }
}

function clearShareFromUrl() {
  const url = new URL(window.location.href);
  url.searchParams.delete("share");
  window.history.replaceState(null, "", url.toString());
}

/** welcome -> name a project -> workspace; a share link opens its own page. */
export default function App() {
  const account = useAccount();
  const [shareToken, setShareToken] = useState(shareTokenFromUrl);
  const [forked, setForked] = useState<WorkflowDoc | null>(null);
  // Each account keeps its own projects in this browser.
  const owner = account.me?.user.id ?? null;

  return (
    <TooltipProvider delayDuration={400} skipDelayDuration={300}>
      <NoticeHost>
        <CommandProvider
          onRecent={(ids) =>
            void projectsApi.putSetting("recent_commands", ids).catch(() => {})
          }
        >
          <div className="h-full w-full">
            {account.status === "loading" ? (
              // Nothing until the account is known: mounting the studio here asked for projects without a session.
              <div className="h-full w-full" aria-busy="true" />
            ) : shareToken ? (
              <ShareScreen
                token={shareToken}
                account={account}
                onForked={(doc) => {
                  clearShareFromUrl();
                  setShareToken(null);
                  setForked(doc);
                }}
                onClose={() => {
                  clearShareFromUrl();
                  setShareToken(null);
                }}
              />
            ) : (
              <Studio
                key={owner ?? "anonymous"}
                owner={owner}
                account={account}
                forked={forked}
                onForkConsumed={() => setForked(null)}
              />
            )}
          </div>
          <SimulationWindow />
          <ScenarioBuilderWindow />
        </CommandProvider>
      </NoticeHost>
    </TooltipProvider>
  );
}

function Studio({
  owner,
  account,
  forked,
  onForkConsumed,
}: {
  owner: string | null;
  account: Account;
  forked: WorkflowDoc | null;
  onForkConsumed: () => void;
}) {
  const session = useStudioSession(owner);
  const notice = useNotice();
  const theme = useTheme(account.status === "signed-in");

  // A Run page address (/runs/<id>, a reload or a shared link): open the run's project; the workspace then
  // opens its workflow and re-attaches to the run (Phase 2.1, lib/run-route.ts).
  const runLinkTried = useRef(false);
  const { openProject, projects, state: sessionState } = session;
  useEffect(() => {
    const id = currentRunId();
    if (!id || runLinkTried.current || sessionState !== "welcome") return;
    if (!projects.length || account.status !== "signed-in") return;
    runLinkTried.current = true;
    api
      .run(id)
      .then((rec) => {
        if (rec.project_id)
          openProject(rec.project_id, rec.workflow_id ?? undefined);
      })
      .catch(() => undefined);
  }, [projects, sessionState, account.status, openProject]);

  // A fork from a share link opens straight into a project.
  useEffect(() => {
    if (forked && account.status === "signed-in") {
      session.openForked(forked);
      onForkConsumed();
    }
  }, [forked, account.status, session, onForkConsumed]);

  return (
    <>
      {account.status === "signed-in" ? <FirstRunExtensions /> : null}
      {session.state === "welcome" ? (
        <WelcomeScreen
          projects={session.projects}
          status={session.status}
          account={account}
          theme={theme}
          onCreateProject={session.startProject}
          onOpenProject={session.openProject}
          onRetry={() => void session.reload()}
          onRestored={() => void session.reload()}
          onUseTemplate={(doc) =>
            session.createAndEnter(
              freeName(
                doc.name,
                session.projects.map((p) => p.name),
              ),
              doc,
            )
          }
          onOpenFile={session.openForked}
          leaving={session.leaving}
        />
      ) : null}

      {session.state === "name" ? (
        <CreateProjectScreen
          onCreate={session.createProject}
          onCreated={(project) => session.enter(project)}
          onBack={session.backToWelcome}
          leaving={session.leaving}
        />
      ) : null}

      {session.state === "workspace" && session.project ? (
        <Workspace
          // A project's workspace state is loaded once, when it opens.
          key={session.project.id}
          project={session.project}
          account={account}
          initialWorkflow={session.initialWorkflow}
          initialDoc={session.initialDoc}
          onSaved={session.projectSaved}
          onRenameProject={(name) => void session.renameProject(name)}
          onCloseProject={session.backToWelcome}
          projects={{
            list: session.projects,
            open: session.openProject,
            create: session.startProject,
            remove: async (id) => {
              await session.deleteProject(id);
              notice({
                message: "Moved the project to the Trash.",
                action: {
                  label: "Undo",
                  run: () =>
                    void projectsApi.restore(id).then(() => session.reload()),
                },
              });
            },
            restored: () => void session.reload(),
          }}
          theme={theme}
        />
      ) : null}
    </>
  );
}

function Workspace({
  project,
  account,
  initialWorkflow,
  initialDoc,
  onSaved,
  onRenameProject,
  onCloseProject,
  projects,
  theme,
}: {
  theme: { choice: ThemeChoice; choose: (c: ThemeChoice) => void };
  projects: ProjectSwitch;
  project: ProjectEntry;
  account: Account;
  initialWorkflow?: string;
  initialDoc?: WorkflowDoc;
  onSaved: (at: Date) => void;
  onRenameProject: (name: string) => void;
  onCloseProject: () => void;
}) {
  const workspace = useWorkspace(project, {
    initialWorkflow,
    initialDoc,
    onSaved,
  });
  return (
    <Suspense fallback={<PaneLoading what={`Opening ${project.name}`} />}>
      <StudioShell
        workspace={workspace}
        account={account}
        theme={theme}
        onRenameProject={onRenameProject}
        onCloseProject={onCloseProject}
        projects={projects}
      />
    </Suspense>
  );
}

/** `name`, or `name 2`, `name 3`, … : the first this account does not use yet (names are unique per account). */
export function freeName(name: string, taken: string[]): string {
  const used = new Set(taken.map((t) => t.trim().toLowerCase()));
  let candidate = name;
  for (let k = 2; used.has(candidate.toLowerCase()); k++)
    candidate = `${name} ${k}`;
  return candidate;
}
