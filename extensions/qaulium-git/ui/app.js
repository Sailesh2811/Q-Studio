const repo = { name: "repo", label: "Repository folder name", type: "text", default: "workflows" };
kit.mount({
  title: "Git",
  subtitle: "keep a workflow under Git, with your own git",
  tabs: [
    { id: "repo", label: "Repository", command: "qaulium.git.init", action: "Initialise", inputs: [repo],
      help: "Creates (or reuses) a repository folder inside this extension's own folder. Letters, digits, '.', '_' and '-' only." },
    { id: "export", label: "Export", command: "qaulium.git.export", action: "Export the open workflow", inputs: [repo],
      help: "Writes the open workflow as stable JSON (sorted keys, 2-space indent) and shows git status and diff --stat." },
    { id: "commit", label: "Commit", command: "qaulium.git.commit", action: "Commit", inputs: [repo, { name: "message", label: "Message", type: "textarea", default: "" }],
      help: "The author is your own git identity (git config user.name / user.email); nothing is invented." },
    { id: "log", label: "Log", command: "qaulium.git.log", action: "Show", inputs: [repo, { name: "limit", label: "How many (1 to 100)", type: "number", default: 20 }] },
    { id: "branches", label: "Branches", command: "qaulium.git.branches", action: "List", inputs: [repo] },
    { id: "create", label: "New branch", command: "qaulium.git.branch-create", action: "Create and switch", inputs: [repo, { name: "branch", label: "Branch name", type: "text", default: "" }] },
    { id: "switch", label: "Switch", command: "qaulium.git.branch-switch", action: "Switch", inputs: [repo, { name: "branch", label: "Branch name", type: "text", default: "" }] },
    { id: "remote", label: "Remote", command: "qaulium.git.remote", action: "Set the remote", inputs: [repo, { name: "url", label: "Remote URL (https:// or ssh)", type: "text", default: "" }],
      help: "Do not put a password or token in the URL; it is refused. Push uses your own credential helper or SSH agent." },
    { id: "push", label: "Push", command: "qaulium.git.push", action: "Push the current branch", inputs: [repo],
      help: "Signing in with GitHub in Studio does not give git push credentials: Studio discards that token on purpose. Set up git's own credentials." },
  ],
});
