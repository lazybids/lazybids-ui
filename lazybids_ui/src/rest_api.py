import os
from pathlib import Path
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlmodel import Session, delete, select

import lazybids

from . import access, models, storage
from .models import get_ds

router = APIRouter(prefix="/api")


@router.get("/datasets", tags=["RESTAPI"])
async def get_datasets(session: Session = Depends(models.get_db)):
    session.expire_all()
    statement = select(models.Dataset)
    if session.info["user"].local:
        return session.exec(statement).all()
    visible = statement.where(models.Dataset.project_id.in_(list(session.info["roles"])))
    return [
        item.model_dump(include={"id", "name", "project_id", "state", "taskID"})
        for item in session.exec(visible)
    ]


@router.get(
    "/dataset/{ds_id}",
    response_model=lazybids.Dataset,
    response_model_exclude_none=True,
    response_model_exclude={"scans", "subjects", "sessions"},
    tags=["RESTAPI"],
)
async def get_dataset(ds_id: int, session: Session = Depends(models.get_db)):
    record = _record(session, ds_id)
    if record.state in (
        models.JobStatus.PENDING,
        models.JobStatus.RUNNING,
        models.JobStatus.FAILURE,
    ):
        raise HTTPException(409, "Import not ready")
    dataset = get_ds(record.folder)
    if session.info["user"].local or session.info.get("download"):
        return dataset
    # Return portable paths without mutating the shared index.
    ds = dataset.model_copy(deep=True)
    ds.folder = Path(".")
    ds.json_file = ds.participants_json = None
    for subject in ds.subjects.values():
        for node in (subject, *subject.sessions.values()):
            node.folder = None
            for scan in node.scans.values():
                scan.files = [Path(p.name) for p in scan.files]
                scan.metadata_files = [Path(p).name for p in scan.metadata_files]
    return ds


def _record(session, ds_id):
    dataset = session.get(models.Dataset, ds_id)
    if dataset is None:
        raise HTTPException(404, "Dataset not found")
    return dataset


def _lookup(items, key):
    if key not in items:
        raise HTTPException(404, "Resource not found")
    return items[key]


@router.delete("/dataset/{ds_id}", tags=["RESTAPI"])
async def delete_dataset(ds_id: int, session: Session = Depends(models.get_db)):
    """Unregister only. A folder may be linked or shared by multiple records."""
    dataset = _record(session, ds_id)
    if dataset.state in (models.JobStatus.PENDING, models.JobStatus.RUNNING):
        raise HTTPException(409, "Wait for import to finish")
    storage.lock_project(session, dataset.project_id)
    linked = session.exec(
        select(access.Snapshot).where(
            access.Snapshot.dataset_id == ds_id, access.Snapshot.preserved_id.is_not(None)
        )
    ).first()
    if linked:
        raise HTTPException(409, "Remove preserved versions from the source history first")
    if session.exec(
        select(access.Snapshot.id).where(access.Snapshot.preserved_id == ds_id)
    ).first():
        raise HTTPException(409, "Remove this version from the source history")
    get_ds.cache_clear()
    session.exec(delete(access.Snapshot).where(access.Snapshot.dataset_id == ds_id))
    if dataset.storage == "managed":
        session.add(access.DetachedStorage(project_id=dataset.project_id, folder=dataset.folder))
    session.delete(dataset)
    session.commit()
    return JSONResponse(status_code=200, content={"status": "success"})


@router.get(
    "/dataset/{ds_id}/subjects",
    response_model=Dict[str, lazybids.Subject],
    response_model_exclude_none=True,
    tags=["RESTAPI"],
    response_model_exclude={"__all__": {"sessions", "scans"}},
)
async def get_subjects(ds_id: int, session: Session = Depends(models.get_db)):
    ds = await get_dataset(ds_id, session)
    return ds.subjects


@router.get(
    "/dataset/{ds_id}/subjects/{sub_id}",
    response_model=lazybids.Subject,
    response_model_exclude_none=True,
    tags=["RESTAPI"],
    response_model_exclude={"sessions", "scans"},
)
async def get_subject(ds_id: int, sub_id: str, session: Session = Depends(models.get_db)):
    ds = await get_dataset(ds_id, session)
    return _lookup(ds.subjects, sub_id)


@router.get(
    "/dataset/{ds_id}/subjects/{sub_id}/scans",
    response_model=Dict[str, lazybids.Scan],
    response_model_exclude_none=True,
    tags=["RESTAPI"],
    response_model_exclude={"__all__": {"table"}},
)
async def get_subject_scans(ds_id: int, sub_id: str, session: Session = Depends(models.get_db)):
    subject = await get_subject(ds_id, sub_id, session)
    return subject.scans


@router.get(
    "/dataset/{ds_id}/subjects/{sub_id}/scans/{scan_id}",
    response_model=lazybids.Scan,
    response_model_exclude_none=True,
    tags=["RESTAPI"],
    response_model_exclude={"table"},
)
async def get_subject_scan(
    ds_id: int, sub_id: str, scan_id: str, session: Session = Depends(models.get_db)
):
    scans = await get_subject_scans(ds_id, sub_id, session)
    return _lookup(scans, scan_id)


@router.get(
    "/dataset/{ds_id}/subjects/{sub_id}/sessions",
    response_model=Dict[str, lazybids.Session],
    response_model_exclude_none=True,
    tags=["RESTAPI"],
    response_model_exclude={"__all__": {"scans"}},
)
async def get_sessions(ds_id: int, sub_id: str, session: Session = Depends(models.get_db)):
    subject = await get_subject(ds_id, sub_id, session)
    return subject.sessions


@router.get(
    "/dataset/{ds_id}/subjects/{sub_id}/sessions/{ses_id}",
    response_model=lazybids.Session,
    response_model_exclude_none=True,
    tags=["RESTAPI"],
    response_model_exclude={"scans"},
)
async def get_session(
    ds_id: int, sub_id: str, ses_id: str, session: Session = Depends(models.get_db)
):
    sessions = await get_sessions(ds_id, sub_id, session)
    return _lookup(sessions, ses_id)


@router.get(
    "/dataset/{ds_id}/subjects/{sub_id}/sessions/{ses_id}/scans",
    response_model=Dict[str, lazybids.Scan],
    response_model_exclude_none=True,
    tags=["RESTAPI"],
    response_model_exclude={"__all__": {"table"}},
)
async def get_session_scans(
    ds_id: int, sub_id: str, ses_id: str, session: Session = Depends(models.get_db)
):
    visit = await get_session(ds_id, sub_id, ses_id, session)
    return visit.scans


@router.get(
    "/dataset/{ds_id}/subjects/{sub_id}/sessions/{ses_id}/scans/{scan_id}",
    response_model=lazybids.Scan,
    response_model_exclude_none=True,
    tags=["RESTAPI"],
    response_model_exclude={"table"},
)
async def get_session_scan(
    ds_id: int, sub_id: str, ses_id: str, scan_id: str, session: Session = Depends(models.get_db)
):
    scans = await get_session_scans(ds_id, sub_id, ses_id, session)
    return _lookup(scans, scan_id)


def short_fname(fname):
    return os.path.split(str(fname))[-1]


@router.get(
    "/dataset/{ds_id}/subject/{s_id}/session/{ses_id}/scan/{scan_id}/files/{fname}",
    response_class=FileResponse,
    tags=["RESTAPI"],
)
async def session_get_scan_file(
    request: Request,
    ds_id: int,
    s_id: str,
    ses_id: str,
    scan_id: str,
    fname: str,
    session: Session = Depends(models.get_db),
):
    session.info["download"] = True
    scans = await get_session_scans(ds_id, s_id, ses_id, session)
    return _file(_lookup(scans, scan_id), fname)


@router.get(
    "/dataset/{ds_id}/subject/{s_id}/scan/{scan_id}/files/{fname}",
    response_class=FileResponse,
    tags=["RESTAPI"],
)
async def subject_get_scan_file(
    request: Request,
    ds_id: int,
    s_id: str,
    scan_id: str,
    fname: str,
    session: Session = Depends(models.get_db),
):
    session.info["download"] = True
    scans = await get_subject_scans(ds_id, s_id, session)
    return _file(_lookup(scans, scan_id), fname)


def _file(scan, fname):
    # Preserve the on-disk encoding, including gzip headers.
    for path in scan.files + scan.metadata_files:
        if short_fname(path) == fname and os.path.isfile(path):
            return FileResponse(path, media_type="application/octet-stream")
    raise HTTPException(404, "File not found")
