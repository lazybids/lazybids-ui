"""Small management surface shared by the standalone and institutional deployments."""

import json
import os
import shutil
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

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
from sqlmodel import Session, select

from . import access, models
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
    return templates.TemplateResponse(
        request,
        "workspace.html",
        {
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


def preserve_files(db, source, label, inventory):
    """Copy one complete study and verify the bytes before making it visible."""
    base = os.getenv("LAZYBIDS_DATA_PATH")
    if not base and not db.info["user"].local:
        raise HTTPException(503, "Managed storage is not configured")
    root = Path(base or "data").resolve()
    if root.is_relative_to(Path(source.folder).resolve()):
        raise HTTPException(422, "Version storage must be outside the study")
    root.mkdir(parents=True, exist_ok=True)
    total = sum(item["bytes"] for item in inventory["files"])
    if total > shutil.disk_usage(root).free * 95 // 100:
        raise HTTPException(507, "Insufficient space for this version")
    destination = root / str(uuid.uuid4())
    with TemporaryDirectory(dir=root) as staging:
        tree = Path(staging) / "study"
        shutil.copytree(source.folder, tree, symlinks=True)
        if manifest(tree) != inventory:
            raise HTTPException(409, "The study changed during preservation")
        copy = models.Dataset(
            name=f"{source.name} · {label}",
            folder=str(destination),
            project_id=source.project_id,
            storage="managed",
            state=models.JobStatus.SUCCESS,
            icon=source.icon,
            description=f"Preserved from dataset {source.id}",
        )
        db.add(copy)
        db.flush()
        tree.rename(destination)
    audit(db, "preserve", source.project_id, source.id, target=str(copy.id))
    return copy.id


@router.post("/api/v1/datasets/{ds_id}/snapshots", status_code=201)
def capture(
    ds_id: int,
    label: str = Form(min_length=1, max_length=100),
    preserve: bool = Form(False),
    db: Session = DB,
):
    if preserve:
        require(db, db.get(models.Dataset, ds_id).project_id, "owner", ds_id)
    item = db.get(models.Dataset, ds_id)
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
    )
    if preserve:
        snapshot.preserved_id = preserve_files(db, item, label, inventory)
    db.add(snapshot)
    db.commit()
    return {
        "id": snapshot.id,
        "files": len(inventory["files"]),
        "preserved_id": snapshot.preserved_id,
    }


@router.get("/api/v1/datasets/{ds_id}/snapshots")
def snapshots(ds_id: int, db: Session = DB):
    return [
        s.model_dump(exclude={"inventory"})
        for s in db.exec(
            select(Snapshot).where(Snapshot.dataset_id == ds_id).order_by(Snapshot.id.desc())
        )
    ]


@router.get("/api/v1/datasets/{ds_id}/snapshots/{snapshot_id}")
def inventory(ds_id: int, snapshot_id: int, db: Session = DB):
    snapshot = db.get(Snapshot, snapshot_id)
    if not snapshot or snapshot.dataset_id != ds_id:
        raise HTTPException(404)
    return json.loads(snapshot.inventory)


@router.post("/admin/datasets/{ds_id}/retry")
def retry(ds_id: int, background_tasks: BackgroundTasks, db: Session = DB):
    item = db.get(models.Dataset, ds_id)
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
