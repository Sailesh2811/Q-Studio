# Projects

> **Status: Shipped.**

A **project** holds your workflows, their folders and the project's [secrets](/guide/code-view#secrets). Projects belong to your organisation and are stored on the platform, so they are the same in every browser you sign in from.

New projects start **empty**. To begin from a ready-made workflow, use a [template](/guide/templates).

## Stored on the platform

- Each project has a name, unique in your organisation (case does not matter), at most 120 characters.
- Each workflow is saved as a document (graph, layout, notebook) with a **revision** number. Edits are saved automatically a moment after you make them.
- Every save names the revision it was based on. If the workflow was changed elsewhere in the meantime (another tab, another person), the save is refused and the newer version opens in its place; a notice says so.
- When the platform cannot be reached, the browser's copy opens, the run bar says *not saved*, and the save is retried.
- A workflow document is limited to 2 MB.

### Moving projects from this browser

Before projects were stored on the platform, they lived in the browser. The first time you sign in from a browser that still has such projects, they are moved to your account, once:

- Each project is created on the platform under the same name. If the name is taken, a suffix is added: *My project (2)*.
- Every workflow you created or edited is uploaded to its project.
- Workflows that used to ship in every project and that you never edited were never stored, so nothing is uploaded for them: they are in the Templates gallery now.
- An **edited copy of one of those formerly shipped workflows** is not uploaded on its own. It waits for your decision (below).
- Nothing is deleted from the browser. If the move is interrupted, it resumes where it stopped, without duplicates.

A notice says how many projects and workflows were moved, and how many edited copies wait for a decision.

### Your edited copies of shipped workflows

When you open a project that has such copies, the dialog **Your edited copies of shipped workflows** lists each one, with when it was last edited. For each, choose:

- **Keep as my workflow** (the default): it becomes a workflow of the project, recorded as created from that template;
- **Discard**: it is not uploaded.

**Apply** carries out your choices. **Decide later** closes the dialog; it opens again with the project. Nothing is discarded without your click, and the browser's copy is untouched either way.

## The Project panel

The **Project** icon at the top of the left rail opens the Project panel. Its **Workflows** list is open by default; below it are **Synced files** (workflows kept in step with a file by `qstudio sync`), **Components** and **Runs**.

Drag the panel's right edge to resize it, or focus the edge and use **←** / **→** (with **Shift** for bigger steps). The width is a per-user setting, remembered across sessions and browsers.

### The workflow list

At the top: **Search workflows**, a sort menu, **+**, and the Trash.

| control | does |
|---|---|
| **Search workflows** | filters by name; matches are listed flat, without folders |
| sort | **Last modified** (the default), **Name** or **Created**. Remembered in this browser |
| **+** | **New workflow**, **From a template…**, **New folder…** |
| Trash | opens the [Trash](#trash) |

Each row shows the workflow's name, a star when it is a favorite, a dot when it has **unsaved changes**, when it was last modified (hover for the exact time), and a **status dot** for its last run:

| status dot | means |
|---|---|
| hollow ring | never run |
| green | the last run succeeded |
| red | the last run failed |
| amber | a run is queued or running |
| grey | the last run ended otherwise (for example cancelled or blocked) |

Hover the dot for the status and the time of that run.

**Favorites** are listed first, in their own section, above **All workflows**.

**Folders** group workflows inside a project. A folder row shows how many workflows it holds; click it to fold or unfold it.

- Drag a workflow (or several selected ones) onto a folder to move them into it. Drop them on the list itself to move them back to the top level.
- Right-click a folder for **Rename folder** (or press **F2** on it) and **Delete folder (keeps its workflows)**: its workflows move to the top level, nothing is deleted.

### Selecting and keyboard

- **Click** opens a workflow.
- **Shift-click** selects a range; **Ctrl-click** (⌘-click on a Mac) adds or removes one workflow.

With a workflow row focused:

| key | does |
|---|---|
| ↑ / ↓ | previous / next workflow (with **Shift**, extends the selection) |
| Enter | opens it |
| F2 | renames it in place (Enter saves, Esc cancels) |
| Delete | moves it, or every selected workflow, to the Trash |
| Shift+F10, or the menu key | opens its context menu |

### The context menu

Right-click a workflow (or press Shift+F10):

| item | does |
|---|---|
| **Open** | opens it |
| **Rename** (F2) | renames it in place |
| **Duplicate** | makes *Copy of …* in the same folder |
| **Add to favorites** / **Remove from favorites** | |
| **Move to** | **Top level**, or one of the project's folders |
| **Export** | Graph (`.qgraph.yaml`), Qiskit script, PennyLane script, OpenQASM 3, Jupyter notebook |
| **Delete** (Del) | moves it to the Trash |

With several workflows selected, the menu acts on all of them: favorites, **Move to**, and **Delete *N* workflows**. Open, Rename, Duplicate and Export apply to one workflow only.

### Trash

Deleting a workflow moves it to the project's **Trash**, and a notice offers **Undo**. In the Trash:

- **Restore** puts the workflow back.
- **Delete permanently** asks first, then removes the workflow and its saved document for good. Its runs and artifacts stay.

Whatever has been in the Trash for **30 days** is removed for good automatically. Studio checks once an hour.

## The project switcher

The project's name at the left of the top bar opens the project menu:

| item | does |
|---|---|
| **Switch to** | your other projects (up to 12; **All projects…** when there are more) |
| **New project…** | creates a project; you name it first |
| **Rename project…** | renames this project |
| **Close project** | goes back to the welcome screen |
| **Delete project…** | asks you to type the project's name to confirm |

A deleted project, with its workflows, moves to the Trash and is removed for good after 30 days. Runs, datasets and artifacts stay. A notice offers **Undo** right after deleting.

**Deleted projects…** in the same menu (and on the welcome screen, when the Trash holds any) lists them, with how long each has left. **Restore** brings a project back with its workflows; **Delete permanently…** asks once more, then removes it for good.

## Appearance and motion

The account menu, at the right of the top bar, holds a personal setting. It is kept per user on the platform, and in the browser so the first screen already uses it:

- **Theme**: **System** (follows your operating system, and changes with it), **Light** or **Dark**.

## API

| | |
|---|---|
| `GET /v1/projects` | your organisation's projects; `?trash=1` for deleted ones; `?name=` checks a new name |
| `POST /v1/projects` | `{name}` |
| `PATCH /v1/projects/{id}` | `{name}` |
| `DELETE /v1/projects/{id}` | to the Trash; `?permanent=1&confirm=1` removes it |
| `POST /v1/projects/{id}/restore` | |
| `GET`, `POST /v1/projects/{id}/workflows` | `?trash=1`; create with `{doc, name?, folder?, template?, id?}` |
| `GET`, `PUT`, `PATCH`, `DELETE /v1/projects/{id}/workflows/{wf}` | `PUT {doc, base_revision, name?}` answers 409 with the current document on a conflict; `PATCH {name?, folder?, favorite?}`; `DELETE` as for projects |
| `POST …/workflows/{wf}/restore`, `POST …/workflows/{wf}/duplicate` | |
| `GET`, `POST /v1/projects/{id}/folders`; `PATCH`, `DELETE …/folders/{folder}` | deleting a folder moves its workflows to the top level |
| `GET`, `PUT /v1/me/settings/{key}` | your settings, such as `theme` and `panel_width` |

Every route is limited to your organisation; settings to you.
