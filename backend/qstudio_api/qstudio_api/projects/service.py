"""Projects and their workflows, kept on the platform (Phase 1.9).

A project belongs to an org. Its workflows are the canvas documents
(``qstudio.workflow`` JSON: graph, layout, notebook) with a revision number:
every save names the revision it was based on, and a save based on an older
one is refused with the current document (409), as synced workflows are.

Deleting is soft: a deleted project or workflow goes to the Trash, where it
can be restored for :data:`TRASH_DAYS` days; the sweeper then purges it.
Permanent deletion is a separate call that must be confirmed.

User settings (theme, panel width, recent commands, …) are small JSON values
per user and key.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from ..auth import Principal
from ..store import SqlStore, uuid7

TRASH_DAYS = 30
MAX_DOC_BYTES = 2_000_000
MAX_SETTING_BYTES = 64_000
NAME_MAX = 120
_SETTING_KEY = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class ProjectError(ValueError):
    def __init__(self, message: str, status: int = 422, current: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.current = current

    @property
    def detail(self) -> Any:
        return {"message": str(self), "current": self.current} if self.current is not None else str(self)


def check_name(name: Any, what: str = "name") -> str:
    """A trimmed, printable name, or the exact reason it is not one."""
    if not isinstance(name, str) or not name.strip():
        raise ProjectError(f"the {what} is empty")
    name = name.strip()
    if len(name) > NAME_MAX:
        raise ProjectError(f"the {what} is longer than {NAME_MAX} characters")
    if _CONTROL.search(name):
        raise ProjectError(f"the {what} contains control characters")
    return name


def _check_doc(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise ProjectError("a workflow document must be a JSON object")
    graph = doc.get("graph")
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
        raise ProjectError("a workflow document needs a graph with nodes")
    if len(json.dumps(doc)) > MAX_DOC_BYTES:
        raise ProjectError(f"a workflow document is limited to {MAX_DOC_BYTES // 1_000_000} MB")
    return doc


_WF_SUMMARY = (
    "w.id, w.project_id, w.name, w.folder, w.favorite, w.revision, w.template_provenance, "
    "w.created, w.updated, w.updated_by, w.deleted_at, "
    # The last run's status, from the runs table (never stored twice).
    "(SELECT r.status FROM runs r WHERE r.org_id = w.org_id AND r.workflow_id = w.id ORDER BY r.created DESC LIMIT 1) AS last_run_status, "
    "(SELECT r.created FROM runs r WHERE r.org_id = w.org_id AND r.workflow_id = w.id ORDER BY r.created DESC LIMIT 1) AS last_run_at"
)


class Projects:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    # -- projects -------------------------------------------------------------------------------
    def _project(self, who: Principal, project_id: str, deleted: bool | None = False) -> dict[str, Any]:
        rows = self.store.query("SELECT * FROM projects WHERE id = ? AND org_id = ?", (project_id, who.org_id))
        if not rows or (deleted is not None and bool(rows[0]["deleted_at"]) != deleted):
            raise ProjectError("unknown project", 404)
        return self._project_view(dict(rows[0]))

    @staticmethod
    def _project_view(r: dict[str, Any]) -> dict[str, Any]:
        out = {k: r[k] for k in ("id", "name", "created", "updated", "created_by", "deleted_at") if k in r}
        if "workflows" in r:
            out["workflows"] = int(r["workflows"] or 0)
        return out

    def _name_taken(self, who: Principal, name: str, but: str | None = None) -> bool:
        rows = self.store.query(
            "SELECT id FROM projects WHERE org_id = ? AND deleted_at IS NULL AND LOWER(name) = LOWER(?)",
            (who.org_id, name),
        )
        return any(r["id"] != but for r in rows)

    def name_status(self, who: Principal, name: Any) -> dict[str, Any]:
        """Whether ``name`` can name a new project, and the exact reason when it can't."""
        try:
            clean = check_name(name, "project name")
        except ProjectError as exc:
            return {"ok": False, "reason": str(exc)}
        if self._name_taken(who, clean):
            return {"ok": False, "reason": f"a project named “{clean}” already exists", "duplicate": True}
        return {"ok": True, "name": clean}

    def list_projects(self, who: Principal, trash: bool = False) -> list[dict[str, Any]]:
        cond = "IS NOT NULL" if trash else "IS NULL"
        rows = self.store.query(
            f"SELECT p.*, (SELECT COUNT(*) FROM project_workflows w WHERE w.project_id = p.id AND w.deleted_at IS NULL) AS workflows "  # noqa: S608 - cond is one of two literals
            f"FROM projects p WHERE p.org_id = ? AND p.deleted_at {cond} ORDER BY p.updated DESC",
            (who.org_id,),
        )
        return [self._project_view(dict(r)) for r in rows]

    def create_project(self, who: Principal, name: Any) -> dict[str, Any]:
        clean = check_name(name, "project name")
        if self._name_taken(who, clean):
            raise ProjectError(f"a project named “{clean}” already exists", 409)
        now = time.time()
        pid = f"p-{uuid7()}"
        self.store.execute(
            "INSERT INTO projects (id, org_id, name, created_by, created, updated) VALUES (?, ?, ?, ?, ?, ?)",
            (pid, who.org_id, clean, who.user_id, now, now),
        )
        return self._project(who, pid)

    def rename_project(self, who: Principal, project_id: str, name: Any) -> dict[str, Any]:
        self._project(who, project_id)
        clean = check_name(name, "project name")
        if self._name_taken(who, clean, but=project_id):
            raise ProjectError(f"a project named “{clean}” already exists", 409)
        self.store.execute("UPDATE projects SET name = ?, updated = ? WHERE id = ? AND org_id = ?", (clean, time.time(), project_id, who.org_id))
        return self._project(who, project_id)

    def delete_project(self, who: Principal, project_id: str, permanent: bool = False, confirm: bool = False) -> dict[str, Any]:
        if permanent:
            p = self._project(who, project_id, deleted=None)
            if not confirm:
                raise ProjectError("permanent deletion must be confirmed (confirm=1)", 409)
            self._purge_project(who.org_id, project_id)
            return {"deleted": p["id"], "permanent": True}
        self._project(who, project_id)
        self.store.execute("UPDATE projects SET deleted_at = ? WHERE id = ? AND org_id = ?", (time.time(), project_id, who.org_id))
        return {"deleted": project_id, "permanent": False, "restorable_days": TRASH_DAYS}

    def restore_project(self, who: Principal, project_id: str) -> dict[str, Any]:
        p = self._project(who, project_id, deleted=True)
        if self._name_taken(who, p["name"]):
            raise ProjectError(f"a project named “{p['name']}” exists again; rename it before restoring this one", 409)
        self.store.execute("UPDATE projects SET deleted_at = NULL, updated = ? WHERE id = ? AND org_id = ?", (time.time(), project_id, who.org_id))
        return self._project(who, project_id)

    def _purge_project(self, org_id: str, project_id: str) -> None:
        self.store.execute("DELETE FROM project_workflows WHERE project_id = ? AND org_id = ?", (project_id, org_id))
        self.store.execute("DELETE FROM project_folders WHERE project_id = ? AND org_id = ?", (project_id, org_id))
        self.store.execute("DELETE FROM project_secrets WHERE project_id = ? AND org_id = ?", (project_id, org_id))
        self.store.execute("DELETE FROM projects WHERE id = ? AND org_id = ?", (project_id, org_id))

    def _touch(self, org_id: str, project_id: str) -> None:
        self.store.execute("UPDATE projects SET updated = ? WHERE id = ? AND org_id = ?", (time.time(), project_id, org_id))

    # -- workflows --------------------------------------------------------------------------------
    def _wf_row(self, who: Principal, project_id: str, wf_id: str, deleted: bool | None = False) -> dict[str, Any]:
        rows = self.store.query(
            "SELECT * FROM project_workflows WHERE id = ? AND project_id = ? AND org_id = ?",
            (wf_id, project_id, who.org_id),
        )
        if not rows or (deleted is not None and bool(rows[0]["deleted_at"]) != deleted):
            raise ProjectError("unknown workflow", 404)
        return dict(rows[0])

    @staticmethod
    def _wf_view(r: dict[str, Any], with_doc: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": r["id"],
            "project_id": r["project_id"],
            "name": r["name"],
            "folder": r.get("folder"),
            "favorite": bool(r.get("favorite")),
            "revision": int(r["revision"]),
            "template": json.loads(r["template_provenance"]) if r.get("template_provenance") else None,
            "created": r["created"],
            "updated": r["updated"],
            "updated_by": r.get("updated_by"),
            "deleted_at": r.get("deleted_at"),
        }
        if "last_run_status" in r:
            out["last_run"] = {"status": r["last_run_status"], "at": r["last_run_at"]} if r.get("last_run_status") else None
        if with_doc:
            out["doc"] = json.loads(r["doc"])
        return out

    def list_workflows(self, who: Principal, project_id: str, trash: bool = False) -> list[dict[str, Any]]:
        self._project(who, project_id)
        cond = "IS NOT NULL" if trash else "IS NULL"
        rows = self.store.query(
            f"SELECT {_WF_SUMMARY} FROM project_workflows w WHERE w.project_id = ? AND w.org_id = ? AND w.deleted_at {cond} ORDER BY w.updated DESC",  # noqa: S608 - constants only
            (project_id, who.org_id),
        )
        return [self._wf_view(dict(r)) for r in rows]

    def get_workflow(self, who: Principal, project_id: str, wf_id: str) -> dict[str, Any]:
        self._project(who, project_id)
        return self._wf_view(self._wf_row(who, project_id, wf_id), with_doc=True)

    def _folder_ok(self, who: Principal, project_id: str, folder: Any) -> str | None:
        if folder in (None, ""):
            return None
        rows = self.store.query("SELECT id FROM project_folders WHERE id = ? AND project_id = ? AND org_id = ?", (folder, project_id, who.org_id))
        if not rows:
            raise ProjectError("unknown folder", 404)
        return str(folder)

    def create_workflow(self, who: Principal, project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self._project(who, project_id)
        doc = _check_doc(body.get("doc"))
        name = check_name(body.get("name") or doc.get("name") or doc["graph"].get("name") or "Untitled workflow", "workflow name")
        folder = self._folder_ok(who, project_id, body.get("folder"))
        template = body.get("template")
        if template is not None:
            if not isinstance(template, dict) or not isinstance(template.get("id"), str):
                raise ProjectError("template provenance needs an id")
            template = {"id": template["id"], "version": str(template.get("version") or ""), "title": str(template.get("title") or "")}
        now = time.time()
        wf_id = str(body.get("id") or f"w-{uuid7()}")
        if not re.fullmatch(r"[\w.-]{1,80}", wf_id):
            raise ProjectError("a workflow id may use letters, digits, '_', '-' and '.' (at most 80)")
        if self.store.query("SELECT id FROM project_workflows WHERE id = ? AND org_id = ?", (wf_id, who.org_id)):
            raise ProjectError("a workflow with this id already exists", 409)
        self.store.execute(
            "INSERT INTO project_workflows (id, project_id, org_id, name, folder, favorite, doc, revision, template_provenance, created, updated, updated_by) "
            "VALUES (?, ?, ?, ?, ?, 0, ?, 1, ?, ?, ?, ?)",
            (wf_id, project_id, who.org_id, name, folder, json.dumps(doc), json.dumps(template) if template else None, now, now, who.user_id),
        )
        self._touch(who.org_id, project_id)
        return self.get_workflow(who, project_id, wf_id)

    def save_workflow(self, who: Principal, project_id: str, wf_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self._project(who, project_id)
        current = self._wf_row(who, project_id, wf_id)
        doc = _check_doc(body.get("doc"))
        base = body.get("base_revision")
        if not isinstance(base, int):
            raise ProjectError("a save names the revision it was based on (base_revision)")
        if base != int(current["revision"]):
            raise ProjectError(
                f"this workflow changed since revision {base} (now {current['revision']})", 409, self._wf_view(current, with_doc=True)
            )
        name = check_name(body.get("name") or current["name"], "workflow name")
        revision = int(current["revision"]) + 1
        ok = self.store.count(
            "UPDATE project_workflows SET doc = ?, name = ?, revision = ?, updated = ?, updated_by = ? WHERE id = ? AND org_id = ? AND revision = ?",
            (json.dumps(doc), name, revision, time.time(), who.user_id, wf_id, who.org_id, current["revision"]),
        )
        if ok == 0:  # someone saved between the read and the write
            raise ProjectError("this workflow changed while saving", 409, self._wf_view(self._wf_row(who, project_id, wf_id), with_doc=True))
        self._touch(who.org_id, project_id)
        return self._wf_view(self._wf_row(who, project_id, wf_id))

    def patch_workflow(self, who: Principal, project_id: str, wf_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Rename, move to a folder or (un)favorite, without touching the document or its revision."""
        self._project(who, project_id)
        self._wf_row(who, project_id, wf_id)
        sets: list[str] = []
        args: list[Any] = []
        if "name" in body:
            sets.append("name = ?")
            args.append(check_name(body["name"], "workflow name"))
        if "folder" in body:
            sets.append("folder = ?")
            args.append(self._folder_ok(who, project_id, body["folder"]))
        if "favorite" in body:
            sets.append("favorite = ?")
            args.append(1 if body["favorite"] else 0)
        if sets:
            self.store.execute(
                f"UPDATE project_workflows SET {', '.join(sets)}, updated = ? WHERE id = ? AND org_id = ?",  # noqa: S608 - fixed column names
                (*args, time.time(), wf_id, who.org_id),
            )
        rows = self.store.query(f"SELECT {_WF_SUMMARY} FROM project_workflows w WHERE w.id = ? AND w.org_id = ?", (wf_id, who.org_id))  # noqa: S608
        return self._wf_view(dict(rows[0]))

    def duplicate_workflow(self, who: Principal, project_id: str, wf_id: str, name: Any = None) -> dict[str, Any]:
        src = self.get_workflow(who, project_id, wf_id)
        new_name = check_name(name, "workflow name") if name else f"Copy of {src['name']}"[:NAME_MAX]
        doc = {**src["doc"], "name": new_name}
        return self.create_workflow(who, project_id, {"doc": doc, "name": new_name, "folder": src["folder"]})

    def delete_workflow(self, who: Principal, project_id: str, wf_id: str, permanent: bool = False, confirm: bool = False) -> dict[str, Any]:
        self._project(who, project_id)
        if permanent:
            self._wf_row(who, project_id, wf_id, deleted=None)
            if not confirm:
                raise ProjectError("permanent deletion must be confirmed (confirm=1)", 409)
            self.store.execute("DELETE FROM project_workflows WHERE id = ? AND org_id = ?", (wf_id, who.org_id))
            return {"deleted": wf_id, "permanent": True}
        self._wf_row(who, project_id, wf_id)
        self.store.execute("UPDATE project_workflows SET deleted_at = ? WHERE id = ? AND org_id = ?", (time.time(), wf_id, who.org_id))
        return {"deleted": wf_id, "permanent": False, "restorable_days": TRASH_DAYS}

    def restore_workflow(self, who: Principal, project_id: str, wf_id: str) -> dict[str, Any]:
        self._project(who, project_id)
        self._wf_row(who, project_id, wf_id, deleted=True)
        self.store.execute("UPDATE project_workflows SET deleted_at = NULL, updated = ? WHERE id = ? AND org_id = ?", (time.time(), wf_id, who.org_id))
        return self.get_workflow(who, project_id, wf_id)

    # -- folders ----------------------------------------------------------------------------------
    def list_folders(self, who: Principal, project_id: str) -> list[dict[str, Any]]:
        self._project(who, project_id)
        rows = self.store.query("SELECT id, name, position FROM project_folders WHERE project_id = ? AND org_id = ? ORDER BY position, name", (project_id, who.org_id))
        return [dict(r) for r in rows]

    def create_folder(self, who: Principal, project_id: str, name: Any) -> dict[str, Any]:
        self._project(who, project_id)
        clean = check_name(name, "folder name")
        pos = self.store.query("SELECT COALESCE(MAX(position), -1) + 1 AS p FROM project_folders WHERE project_id = ? AND org_id = ?", (project_id, who.org_id))[0]["p"]
        fid = f"f-{uuid7()}"
        self.store.execute("INSERT INTO project_folders (id, project_id, org_id, name, position) VALUES (?, ?, ?, ?, ?)", (fid, project_id, who.org_id, clean, int(pos)))
        return {"id": fid, "name": clean, "position": int(pos)}

    def rename_folder(self, who: Principal, project_id: str, folder_id: str, name: Any) -> dict[str, Any]:
        self._project(who, project_id)
        self._folder_ok(who, project_id, folder_id)
        clean = check_name(name, "folder name")
        self.store.execute("UPDATE project_folders SET name = ? WHERE id = ? AND org_id = ?", (clean, folder_id, who.org_id))
        return next(f for f in self.list_folders(who, project_id) if f["id"] == folder_id)

    def delete_folder(self, who: Principal, project_id: str, folder_id: str) -> dict[str, Any]:
        """Removes the folder; its workflows move to the project's top level (nothing is deleted)."""
        self._project(who, project_id)
        self._folder_ok(who, project_id, folder_id)
        moved = self.store.count("UPDATE project_workflows SET folder = NULL WHERE folder = ? AND org_id = ?", (folder_id, who.org_id))
        self.store.execute("DELETE FROM project_folders WHERE id = ? AND org_id = ?", (folder_id, who.org_id))
        return {"deleted": folder_id, "moved_to_top": moved}

    # -- trash ------------------------------------------------------------------------------------
    def purge_expired(self, now: float | None = None) -> dict[str, int]:
        """Permanently removes whatever has been in the Trash longer than :data:`TRASH_DAYS`."""
        from ..retention import trash_days

        cutoff = (now or time.time()) - trash_days() * 86400
        wfs = self.store.count("DELETE FROM project_workflows WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,))
        old = self.store.query("SELECT id, org_id FROM projects WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,))
        for p in old:
            self._purge_project(p["org_id"], p["id"])
        return {"workflows": wfs, "projects": len(old)}

    def start_sweeper(self, interval_s: float = 3600.0) -> None:
        from ..lifecycle import draining, loops

        loops.register("trash-purge", interval_s)

        def loop() -> None:
            while True:
                time.sleep(interval_s)
                if draining.is_set():
                    return
                with loops.tick("trash-purge", interval_s):
                    try:
                        self.purge_expired()
                    except Exception:  # noqa: S110 - the next round retries; a failure must not kill the thread
                        pass

        threading.Thread(target=loop, name="trash-purge", daemon=True).start()

    # -- user settings ----------------------------------------------------------------------------
    def get_setting(self, who: Principal, key: str) -> Any:
        if not _SETTING_KEY.match(key):
            raise ProjectError("unknown setting", 404)
        rows = self.store.query("SELECT value FROM user_settings WHERE user_id = ? AND key = ?", (who.user_id, key))
        return json.loads(rows[0]["value"]) if rows else None

    def put_setting(self, who: Principal, key: str, value: Any) -> Any:
        if not _SETTING_KEY.match(key):
            raise ProjectError("a setting key is lowercase letters, digits, '_', '-' or '.' (at most 64)")
        text = json.dumps(value)
        if len(text) > MAX_SETTING_BYTES:
            raise ProjectError(f"a setting is limited to {MAX_SETTING_BYTES // 1000} kB")
        now = time.time()
        if self.store.count("UPDATE user_settings SET value = ?, updated = ? WHERE user_id = ? AND key = ?", (text, now, who.user_id, key)) == 0:
            self.store.execute("INSERT INTO user_settings (user_id, key, value, updated) VALUES (?, ?, ?, ?)", (who.user_id, key, text, now))
        return value
