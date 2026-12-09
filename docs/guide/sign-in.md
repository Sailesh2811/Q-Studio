# Sign in

> **Status: Shipped.** Qaulium Studio runs on your computer. Its start screen asks once whose projects the
> window shows: this computer's single local user, or a person signed in with GitHub when the server offers it.

## The start screen

The first screen has three panes.

- **Left, the side bar:** who is signed in (with **Sign out**), **Documentation**, **Deleted projects** when the
  Trash holds any, what lives in a project, tools, the first guide pages, and the theme. At the foot, this copy's version and whether its server answers.
- **Middle:** a greeting, then the choice: **Continue on this computer** or **Sign in with GitHub**.
  Once made, **Start** (**New project**, **Resume** your latest project, **Open a workflow file…**) and **Recent
  projects** with their real last-edit times take its place.
- **Right, the panel:** the shipped examples as tiles, two to a row, each drawn as its own graph and marked
  with its category's colour. **Featured** first; **All** or a category shows every one.

Until you choose, the middle offers only the choice. An example picked before choosing opens as soon as you do.

## Continue on this computer

Studio is its one local user: every project lives in this install's data folder (**About** shows where). The
choice is kept in this browser, so the screen does not ask again. **Sign out**, in the side bar or in the
workspace's account menu, forgets it and shows the choice again; nothing else changes.

## Sign in with GitHub

Offered only when the server is set up for it: `QSTUDIO_GITHUB_CLIENT_ID`, `QSTUDIO_GITHUB_CLIENT_SECRET` and
`QSTUDIO_GITHUB_REDIRECT_URI` (the address GitHub returns to: Studio's `/auth/github/callback` route) all set
in the settings file, `~/.config/qaulium-studio/settings.toml` on Linux (Studio reads no environment variables).
Without them the start screen says so in place of the GitHub block, and offers no other way in.

What happens: the browser goes to GitHub, you approve the app, and GitHub sends you back signed in. Studio
reads your GitHub id, login, name and verified primary email, keeps **no GitHub token**, and never calls GitHub
on your behalf. Your projects are kept under your GitHub identity, apart from the local user's. The session is
Studio's own token, kept in this browser until it expires or you sign out.

If the GitHub sign-in fails, the start screen says why (cancelled, could not be verified, or not completed) and
offers it again. A session the server no longer accepts returns you to the choice with the same note.

## Server not reachable

When Studio's server does not answer, the start screen says so with **Retry** and takes no choice: nothing can
be opened without it. In the desktop app the server starts with the app; in a browser, start it with
`uv run qstudio serve` and press **Retry**.
