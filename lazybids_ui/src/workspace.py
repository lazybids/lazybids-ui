"""Small management surface shared by the standalone and institutional deployments."""

import json
import os
import shutil
import time
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Query,
    Request,
)
from fastapi.responses import RedirectResponse
from lazybids.provenance import manifest, validate
from sqlalchemy.orm import defer
from sqlmodel import Session, select

from . import access, models, storage, versions
from .access import Audit, Membership, Project, Snapshot, allowed, audit, require
from .html_api import templates

router = APIRouter()
DB = Depends(models.get_db)


@router.get("/healthz")
def health():
    with Session(models.engine) as db:
        db.exec(select(Project.id).limit(1)).first()
    return {"status": "ok"}


@router.get("/admin")
def dashboard(request: Request, db: Session = DB):
    user = db.info["user"]
    projects = [
        p
        for p in db.exec(select(Project).order_by(Project.id))
        if user.admin or allowed(db, p.id, "viewer")
    ]
    owners = [p for p in projects if allowed(db, p.id, "owner")]
    members = db.exec(
        select(Membership).where(
            Membership.project_id.in_([p.id for p in owners]),
            Membership.issuer.in_([user.issuer, "group:" + user.issuer]),
        )
    ).all()
    datasets = [d for d in db.exec(select(models.Dataset)) if allowed(db, d.project_id, "viewer")]
    editable = [d.id for d in datasets if allowed(db, d.project_id, "curator")]
    history = (
        db.exec(select(Audit).order_by(Audit.id.desc()).limit(30)).all() if user.auditor else []
    )
    root = Path(os.getenv("LAZYBIDS_DATA_PATH", "data")).resolve()
    stats = shutil.disk_usage(root if root.exists() else root.parent) if user.admin else None
    reports = {
        p.id: storage.usage(db, p, include_linked=True)
        for p in projects
        if user.admin or allowed(db, p.id, "researcher")
    }
    history_rows = db.exec(
        select(Snapshot)
        .options(defer(Snapshot.inventory))
        .where(
            Snapshot.dataset_id.in_(
                [d.id for d in datasets if allowed(db, d.project_id, "researcher")]
            )
        )
        .order_by(Snapshot.id)
    ).all()
    trees = {}
    copies = set()
    for row in history_rows:
        trees.setdefault(row.dataset_id, {}).setdefault(row.parent_id, []).append(row)
        if row.preserved_id:
            copies.add(row.preserved_id)
    return templates.TemplateResponse(
        request,
        "workspace.html",
        {
            "reports": reports,
            "trees": trees,
            "copies": copies,
            "versions": history_rows,
            "readable": storage.readable,
            "user": user,
            "projects": projects,
            "owners": owners,
            "owner_ids": [p.id for p in owners],
            "members": members,
            "datasets": datasets,
            "editable": editable,
            "history": history,
            "storage": stats,
            "roles": access.ROLES,
            "grants": db.info["roles"],
            "now": int(time.time()),
            "cache": models.get_ds.cache_info(),
            "database": models.engine.dialect.name,
        },
    )


@router.post("/admin/projects")
def project(
    name: str = Form(min_length=1, max_length=100),
    owner: str = Form(min_length=1),
    db: Session = DB,
):
    user = db.info["user"]
    if not user.admin:
        raise HTTPException(403)
    if db.exec(select(Project).where(Project.name == name)).first():
        raise HTTPException(409, "Project already exists")
    item = Project(name=name)
    db.add(item)
    db.flush()
    db.add(Membership(project_id=item.id, issuer=user.issuer, subject=owner, role="owner"))
    audit(db, "project.create", item.id, target=owner)
    db.commit()
    return RedirectResponse("/admin", 303)


@router.post("/admin/members")
def membership(
    project_id: int = Form(),
    subject: str = Form(min_length=1),
    role: str = Form(),
    group: bool = Form(False),
    days: int = Form(0, ge=0, le=3650),
    db: Session = DB,
):
    user = db.info["user"]
    require(db, project_id, "owner")
    if subject == user.subject or role not in (*access.ROLES, "revoke"):
        raise HTTPException(422, "Choose a different member and a valid role")
    if not db.get(Project, project_id):
        raise HTTPException(404)
    issuer = ("group:" if group else "") + user.issuer
    member = db.get(Membership, (project_id, issuer, subject))
    if role == "revoke":
        if not member:
            raise HTTPException(404)
        db.delete(member)
    else:
        member = member or Membership(project_id=project_id, issuer=issuer, subject=subject)
        member.role = role
        member.expires = int(time.time()) + days * 86400 if days else None
        db.add(member)
    audit(db, ("group." if group else "member.") + role, project_id, target=subject)
    db.commit()
    return RedirectResponse("/admin", 303)


@router.post("/admin/cache")
def clear_cache(db: Session = DB):
    if not db.info["user"].admin:
        raise HTTPException(403)
    models.get_ds.cache_clear()
    audit(db, "cache.clear")
    db.commit()
    return RedirectResponse("/admin", 303)


@router.get("/api/v1/datasets/{ds_id}/subjects")
def subjects(
    ds_id: int, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500), db: Session = DB
):
    record = db.get(models.Dataset, ds_id)
    if record.state and record.state != models.JobStatus.SUCCESS:
        raise HTTPException(409, "Import not ready")
    items = models.get_ds(record.folder).subjects
    return {
        "total": len(items),
        "offset": offset,
        "items": [
            {"id": key, "sessions": sorted(items[key].sessions), "scans": sorted(items[key].scans)}
            for key in sorted(items)[offset : offset + limit]
        ],
    }


@router.get("/api/v1/datasets/{ds_id}/validation")
def validation(ds_id: int, db: Session = DB):
    return {"profile": "basic", "issues": validate(db.get(models.Dataset, ds_id).folder)}


@router.post("/admin/projects/{project_id}/budget")
def budget(
    project_id: int,
    unit: int = Form(1),
    budget_bytes: int | None = Form(None, ge=0, le=2**63 - 1),
    db: Session = DB,
):
    if not db.info["user"].admin:
        raise HTTPException(403)
    if unit not in (1, 2**20, 2**30, 2**40):
        raise HTTPException(422, "Unknown budget unit")
    if budget_bytes is not None:
        budget_bytes *= unit
        if budget_bytes >= 2**63:
            raise HTTPException(422, "Budget too large")
    project = storage.lock_project(db, project_id)
    if not project:
        raise HTTPException(404)
    if (
        budget_bytes is not None
        and db.exec(
            select(models.Dataset.id).where(
                models.Dataset.project_id == project_id,
                models.Dataset.state.in_([models.JobStatus.RUNNING, models.JobStatus.PENDING]),
            )
        ).first()
    ):
        raise HTTPException(409, "Wait for active downloads to finish")
    project.budget_bytes = budget_bytes
    audit(db, "storage.budget", project_id, target=str(budget_bytes))
    db.commit()
    return RedirectResponse("/admin", 303)


@router.get("/api/v1/projects/{project_id}/storage")
def project_storage(project_id: int, db: Session = DB):
    if not db.info["user"].admin:
        require(db, project_id, "owner")
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404)
    result = storage.usage(db, project, include_linked=True)
    if not allowed(db, project_id, "owner"):
        result.pop("datasets")
    return result


@router.get("/api/v1/datasets/{ds_id}/storage")
def dataset_storage(ds_id: int, db: Session = DB):
    item = db.get(models.Dataset, ds_id)
    report = storage.usage(db, db.get(Project, item.project_id), include_linked=True)
    return {"storage": item.storage, "size": report["datasets"][ds_id]}


@router.delete("/api/v1/datasets/{ds_id}/snapshots/{snapshot_id}")
def delete_version(ds_id: int, snapshot_id: int, db: Session = DB):
    versions.remove(db, db.get(models.Dataset, ds_id), snapshot_id, manifest)
    return {"removed": snapshot_id}


@router.post("/admin/datasets/{ds_id}/snapshots/{snapshot_id}/remove")
def remove_version(ds_id: int, snapshot_id: int, confirm: int = Form(), db: Session = DB):
    if confirm != snapshot_id:
        raise HTTPException(422, "Enter the version number to confirm")
    delete_version(ds_id, snapshot_id, db)
    return RedirectResponse("/admin", 303)


@router.post("/api/v1/datasets/{ds_id}/snapshots", status_code=201)
def capture(
    ds_id: int,
    label: str = Form(min_length=1, max_length=100),
    preserve: bool = Form(False),
    parent_id: int | None = Form(None, ge=0),
    dashboard: bool = Form(False),
    db: Session = DB,
):
    if preserve:
        require(db, db.get(models.Dataset, ds_id).project_id, "owner", ds_id)
    item = db.get(models.Dataset, ds_id)
    storage.lock_project(db, item.project_id)
    if db.exec(select(Snapshot.id).where(Snapshot.preserved_id == ds_id)).first():
        raise HTTPException(409, "Branch from the original dataset")
    if parent_id is None:
        parent_id = db.exec(
            select(Snapshot.id)
            .where(Snapshot.dataset_id == ds_id, Snapshot.removed.is_(False))
            .order_by(Snapshot.id.desc())
        ).first()
    if parent_id:
        parent = db.get(Snapshot, parent_id)
        if not parent or parent.removed or parent.dataset_id != ds_id:
            raise HTTPException(422, "Invalid parent version")
    if not Path(item.folder).is_dir():
        raise HTTPException(409, "Dataset unavailable")
    if item.state and item.state != models.JobStatus.SUCCESS:
        raise HTTPException(409, "Import not ready")
    try:
        inventory = manifest(item.folder)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    snapshot = Snapshot(
        dataset_id=ds_id,
        project_id=item.project_id,
        actor=db.info["user"].subject,
        label=label,
        inventory=json.dumps(inventory),
        parent_id=parent_id or None,
    )
    if preserve:
        try:
            copy = versions.preserve(db, item, label, inventory, manifest)
        except (ValueError, OSError) as exc:
            raise HTTPException(409, "Could not preserve and verify this study") from exc
        snapshot.preserved_id = copy.id
    db.add(snapshot)
    try:
        db.commit()
    except Exception:
        if preserve:
            shutil.rmtree(copy.folder)
        raise
    if dashboard:
        return RedirectResponse("/admin", 303)
    return {
        "id": snapshot.id,
        "files": len(inventory["files"]),
        "parent_id": snapshot.parent_id,
        "full_bytes": sum(f["bytes"] for f in inventory["files"]),
        "preserved_id": snapshot.preserved_id,
    }


@router.get("/api/v1/datasets/{ds_id}/snapshots")
def snapshots(ds_id: int, db: Session = DB):
    return [
        s.model_dump(exclude={"inventory"})
        | {"full_bytes": sum(f["bytes"] for f in json.loads(s.inventory)["files"])}
        for s in db.exec(
            select(Snapshot)
            .where(Snapshot.dataset_id == ds_id, Snapshot.removed.is_(False))
            .order_by(Snapshot.id.desc())
            .execution_options(yield_per=1)
        )
    ]


@router.get("/api/v1/datasets/{ds_id}/snapshots/{snapshot_id}")
def inventory(ds_id: int, snapshot_id: int, db: Session = DB):
    snapshot = db.get(Snapshot, snapshot_id)
    if not snapshot or snapshot.removed or snapshot.dataset_id != ds_id:
        raise HTTPException(404)
    return json.loads(snapshot.inventory)


@router.post("/admin/datasets/{ds_id}/retry")
def retry(ds_id: int, background_tasks: BackgroundTasks, db: Session = DB):
    item = db.get(models.Dataset, ds_id)
    storage.check_budget(db, storage.lock_project(db, item.project_id), None)
    if not item.OpenNeuroID or item.storage != "managed" or item.state != models.JobStatus.FAILURE:
        raise HTTPException(409, "Only failed managed downloads can be retried")
    item.state = models.JobStatus.PENDING
    db.add(item)
    db.commit()
    background_tasks.add_task(
        models.openneuro_download_task,
        item.OpenNeuroID,
        item.OpenNeuroVersion or "latest",
        item.folder,
        item.taskID,
    )
    return RedirectResponse("/admin", 303)


@router.get("/api/v1/datasets/{ds_id}/snapshots/{snapshot_id}/verify")
def verify(ds_id: int, snapshot_id: int, db: Session = DB):
    saved = inventory(ds_id, snapshot_id, db)
    current = manifest(db.get(models.Dataset, ds_id).folder)
    result = {"matches": saved == current, "files": len(current["files"])}
    snapshot = db.get(Snapshot, snapshot_id)
    if snapshot.preserved_id:
        copy = db.get(models.Dataset, snapshot.preserved_id)
        if not copy or copy.project_id != snapshot.project_id:
            raise HTTPException(409, "Preserved version missing")
        if not db.info["user"].local:
            access.check_tree(copy.folder, True)
        result["preserved_matches"] = manifest(copy.folder) == saved
    return result
