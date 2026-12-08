"""Project routes (``/v1``). Every route is scoped to the caller's org; settings to the caller.

  GET    /v1/projects                         ?trash=1   (?name= checks a new name)
  POST   /v1/projects                         {name}
  PATCH  /v1/projects/{project_id}            {name}
  DELETE /v1/projects/{project_id}            soft (Trash); ?permanent=1&confirm=1 removes it
  POST   /v1/projects/{project_id}/restore
  GET    /v1/projects/{project_id}/workflows  ?trash=1
  POST   /v1/projects/{project_id}/workflows  {doc, name?, folder?, template?, id?}
  GET    /v1/projects/{project_id}/workflows/{workflow_id}
  PUT    /v1/projects/{project_id}/workflows/{workflow_id}            {doc, base_revision, name?}  (409 on conflict)
  PATCH  /v1/projects/{project_id}/workflows/{workflow_id}            {name?, folder?, favorite?}
  DELETE /v1/projects/{project_id}/workflows/{workflow_id}            soft; ?permanent=1&confirm=1
  POST   /v1/projects/{project_id}/workflows/{workflow_id}/restore
  POST   /v1/projects/{project_id}/workflows/{workflow_id}/duplicate  {name?}
  GET    /v1/projects/{project_id}/folders    POST {name}
  PATCH  /v1/projects/{project_id}/folders/{folder_id}  {name}     DELETE (workflows move to the top)
  GET    /v1/projects/{project_id}/secrets          names, dates, "available to notebook" (never values)
  PUT    /v1/projects/{project_id}/secrets/{name}   {value, notebook?}
  PATCH  /v1/projects/{project_id}/secrets/{name}   {notebook}
  DELETE /v1/projects/{project_id}/secrets/{name}
  GET    /v1/me/settings/{key}                PUT {value}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ..auth import Principal
from ..vault import ProjectSecrets, VaultError
from .service import ProjectError, Projects


def make_router(projects: Projects, current: Any, secrets: ProjectSecrets | None = None) -> APIRouter:
    r = APIRouter()

    def call(fn: Any, *args: Any, **kw: Any) -> Any:
        try:
            return fn(*args, **kw)
        except ProjectError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        except VaultError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def secret_store() -> ProjectSecrets:
        if secrets is None:
            raise HTTPException(501, "project secrets are not available here")
        return secrets

    @r.get("/v1/projects/{project_id}/secrets")
    def list_secrets(project_id: str, who: Principal = Depends(current)) -> Any:
        call(projects._project, who, project_id)
        return call(secret_store().names, who.org_id, project_id)

    @r.put("/v1/projects/{project_id}/secrets/{name}")
    def put_secret(project_id: str, name: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        call(projects._project, who, project_id)
        value = body.get("value")
        return call(secret_store().put, who.org_id, project_id, name, value if isinstance(value, str) else "", bool(body.get("notebook", True)))

    @r.patch("/v1/projects/{project_id}/secrets/{name}")
    def toggle_secret(project_id: str, name: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        call(projects._project, who, project_id)
        return call(secret_store().set_notebook, who.org_id, project_id, name, bool(body.get("notebook")))

    @r.delete("/v1/projects/{project_id}/secrets/{name}")
    def delete_secret(project_id: str, name: str, who: Principal = Depends(current)) -> Any:
        call(projects._project, who, project_id)
        call(secret_store().delete, who.org_id, project_id, name)
        return {"deleted": name}

    # Bodies are plain objects, validated by the service after the ownership check,
    # so another org's caller learns nothing from a validation error.
    @r.get("/v1/projects")
    def list_projects(trash: bool = False, name: str | None = None, who: Principal = Depends(current)) -> Any:
        if name is not None:
            return projects.name_status(who, name)
        return call(projects.list_projects, who, trash)

    @r.post("/v1/projects", status_code=201)
    def create_project(body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(projects.create_project, who, body.get("name"))

    @r.patch("/v1/projects/{project_id}")
    def rename_project(project_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(projects.rename_project, who, project_id, body.get("name"))

    @r.delete("/v1/projects/{project_id}")
    def delete_project(project_id: str, permanent: bool = False, confirm: bool = False, who: Principal = Depends(current)) -> Any:
        return call(projects.delete_project, who, project_id, permanent, confirm)

    @r.post("/v1/projects/{project_id}/restore")
    def restore_project(project_id: str, who: Principal = Depends(current)) -> Any:
        return call(projects.restore_project, who, project_id)

    @r.get("/v1/projects/{project_id}/workflows")
    def list_workflows(project_id: str, trash: bool = False, who: Principal = Depends(current)) -> Any:
        return call(projects.list_workflows, who, project_id, trash)

    @r.post("/v1/projects/{project_id}/workflows", status_code=201)
    def create_workflow(project_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(projects.create_workflow, who, project_id, body)

    @r.get("/v1/projects/{project_id}/workflows/{workflow_id}")
    def get_workflow(project_id: str, workflow_id: str, who: Principal = Depends(current)) -> Any:
        return call(projects.get_workflow, who, project_id, workflow_id)

    @r.put("/v1/projects/{project_id}/workflows/{workflow_id}")
    def save_workflow(project_id: str, workflow_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(projects.save_workflow, who, project_id, workflow_id, body)

    @r.patch("/v1/projects/{project_id}/workflows/{workflow_id}")
    def patch_workflow(project_id: str, workflow_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(projects.patch_workflow, who, project_id, workflow_id, body)

    @r.delete("/v1/projects/{project_id}/workflows/{workflow_id}")
    def delete_workflow(project_id: str, workflow_id: str, permanent: bool = False, confirm: bool = False, who: Principal = Depends(current)) -> Any:
        return call(projects.delete_workflow, who, project_id, workflow_id, permanent, confirm)

    @r.post("/v1/projects/{project_id}/workflows/{workflow_id}/restore")
    def restore_workflow(project_id: str, workflow_id: str, who: Principal = Depends(current)) -> Any:
        return call(projects.restore_workflow, who, project_id, workflow_id)

    @r.post("/v1/projects/{project_id}/workflows/{workflow_id}/duplicate", status_code=201)
    def duplicate_workflow(project_id: str, workflow_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(projects.duplicate_workflow, who, project_id, workflow_id, body.get("name"))

    @r.get("/v1/projects/{project_id}/folders")
    def list_folders(project_id: str, who: Principal = Depends(current)) -> Any:
        return call(projects.list_folders, who, project_id)

    @r.post("/v1/projects/{project_id}/folders", status_code=201)
    def create_folder(project_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(projects.create_folder, who, project_id, body.get("name"))

    @r.patch("/v1/projects/{project_id}/folders/{folder_id}")
    def rename_folder(project_id: str, folder_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(projects.rename_folder, who, project_id, folder_id, body.get("name"))

    @r.delete("/v1/projects/{project_id}/folders/{folder_id}")
    def delete_folder(project_id: str, folder_id: str, who: Principal = Depends(current)) -> Any:
        return call(projects.delete_folder, who, project_id, folder_id)

    @r.get("/v1/me/settings/{key}")
    def get_setting(key: str, who: Principal = Depends(current)) -> Any:
        return {"key": key, "value": call(projects.get_setting, who, key)}

    @r.put("/v1/me/settings/{key}")
    def put_setting(key: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return {"key": key, "value": call(projects.put_setting, who, key, body.get("value"))}

    return r
