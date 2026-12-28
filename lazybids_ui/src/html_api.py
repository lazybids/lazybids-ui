import os
import re
import shutil
from base64 import b64encode
from html import escape
from io import BytesIO
from pathlib import Path
from typing import Optional, Union
from urllib.parse import quote

import pandas as pd
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from PIL import Image
from sqlmodel import Session, select

from . import access, models, overview, rest_api, storage

router = APIRouter(prefix="/html", tags=["HTML"])

templates = Jinja2Templates(directory=Path(__file__).resolve().parents[1] / "templates")


# Helper functions
def to_subject_url(subject_id, ds_id):
    subject_id = escape(subject_id)
    return f"<a class='btn btn-outline btn-primary btn-xs' href='/html/dataset/{ds_id}/subject/{subject_id}'>{subject_id}</a>"


def to_session_url(subject_id, session_id, ds_id):
    subject_id, session_id = escape(subject_id), escape(session_id)
    return f"<a class='btn btn-outline btn-secondary btn-xs' href='/html/dataset/{ds_id}/subject/{subject_id}/session/{session_id}'>{session_id}</a>"


def to_file_url(ds_id, s_id, ses_id, scan_id, file_names):
    base = f"/api/dataset/{ds_id}/subject/{s_id}"
    if ses_id:
        base += f"/session/{ses_id}"
    links = []
    for path in file_names:
        name = Path(path).name
        url = f"{base}/scan/{scan_id}/files/{quote(name)}"
        links.append(
            f"<a class='btn btn-outline btn-accent btn-xs' href='{escape(url)}'>{escape(name)}</a>"
        )
    return " ".join(links)


def dataset_icon(upload):
    # Store a small PNG thumbnail, independent of user-supplied filenames.
    try:
        with Image.open(upload.file) as image:
            image.thumbnail((200, 200))
            buffer = BytesIO()
            image.convert("RGBA").save(buffer, "PNG")
    except (OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Invalid icon") from exc
    encoded = b64encode(buffer.getvalue()).decode("ascii")
    return f'<img src="data:image/png;base64,{encoded}" alt="Dataset icon">'


def needs_full_page_render(request):
    if "hx-request" not in request.headers.keys():
        return True
    elif (
        "hx-history-restore-request" in request.headers.keys()
        and request.headers["hx-history-restore-request"] == "true"
    ):
        return True
    return False


# Routes
@router.get("/datasets", response_class=HTMLResponse)
async def datasets(request: Request, session: Session = Depends(models.get_db)):
    if needs_full_page_render(request):
        context = {"request": request, "mainViewURL": "/html/datasets"}
        return templates.TemplateResponse(request, "root.html", context)
    else:
        # Refresh the session to ensure we have the latest data
        session.expire_all()
        projects = [
            p
            for p in session.exec(select(access.Project))
            if access.allowed(session, p.id, "curator")
        ]
        context = {
            "datasets": await rest_api.get_datasets(session),
            "request": request,
            "projects": projects,
            "local": session.info["user"].local,
        }
        return templates.TemplateResponse(request, "components/datasets.html", context)


@router.get("/dataset_card/{ds_id}", response_class=HTMLResponse)
async def dataset_card(request: Request, ds_id: int, session: Session = Depends(models.get_db)):
    statement = select(models.Dataset).where(models.Dataset.id == ds_id)
    dataset = session.exec(statement).first()
    if not dataset:
        return None

    size = None
    if access.allowed(session, dataset.project_id, "researcher"):
        try:
            size = storage.measure(dataset.folder, set())
        except (OSError, ValueError):
            pass
    context = {
        "dataset": dataset,
        "ds_id": ds_id,
        "size": size,
        "readable": storage.readable,
        "request": request,
        "can_edit": access.allowed(session, dataset.project_id, "curator"),
        "can_read": access.allowed(session, dataset.project_id, "researcher"),
    }

    return templates.TemplateResponse(request, "components/dataset_card.html", context)


@router.post("/datasets/create", response_class=HTMLResponse)
def create_dataset(
    request: Request,
    background_tasks: BackgroundTasks,
    name: str = Form(...),
    project_id: int = Form(1),
    folder: Optional[str] = Form(None),
    DatabaseID: Optional[str] = Form(None),
    Version: Optional[str] = Form(None),
    CopyFolder: Optional[str] = Form(None),
    icon: Union[UploadFile, None] = None,
    zipfile: Union[UploadFile, None] = None,
    session: Session = Depends(models.get_db),
):
    access.require(session, project_id, "curator")
    if not session.get(access.Project, project_id):
        raise HTTPException(404, "Unknown project")
    if not session.info["user"].local:
        if DatabaseID and not re.fullmatch("ds[0-9]{6,}", DatabaseID):
            raise HTTPException(422, "Invalid OpenNeuro identifier")
        if folder:
            access.require(session, project_id, "owner")
            if not session.info["user"].admin:
                raise HTTPException(
                    403, "Linking a server path requires a project owner with server privileges"
                )
            access.check_tree(folder, False)
        if (CopyFolder or DatabaseID or zipfile) and not os.getenv("LAZYBIDS_DATA_PATH"):
            raise HTTPException(503, "No managed storage configured")
    creation = models.DatasetCreate(
        name=name,
        folder=folder,
        DatabaseID=DatabaseID,
        Version=Version,
        CopyFolder=CopyFolder == "on",
        icon=dataset_icon(icon) if icon else None,
    )
    project = storage.lock_project(session, project_id)
    if DatabaseID:
        storage.check_budget(session, project, None)
    remaining = None
    if project.budget_bytes is not None and (zipfile or creation.CopyFolder):
        report = storage.usage(session, project)
        remaining = report["remaining_bytes"]
        if remaining is None:
            raise HTTPException(409, "Cannot measure managed storage")
        if creation.CopyFolder and folder:
            try:
                full = storage.measure(folder, set())["full_bytes"]
            except (OSError, ValueError) as exc:
                raise HTTPException(422, "Cannot measure source") from exc
            if full > remaining:
                raise HTTPException(507, "Project storage budget exceeded")
    dataset = creation.create_dataset(
        background_tasks, zipfile.file if zipfile else None, remaining
    )
    if dataset.storage == "managed" and not DatabaseID and project.budget_bytes is not None:
        try:
            storage.check_budget(
                session, project, storage.measure(dataset.folder, set())["effective_bytes"]
            )
        except Exception:
            shutil.rmtree(dataset.folder)
            raise
    dataset.project_id = project_id
    session.add(dataset)
    session.flush()
    access.audit(session, "register", project_id, dataset.id)
    session.commit()
    return templates.TemplateResponse(
        request, "components/redirect_home.html", context={"request": request}
    )


@router.get("/dataset/{ds_id}", response_class=HTMLResponse)
async def get_dataset(request: Request, ds_id: int, session: Session = Depends(models.get_db)):
    if needs_full_page_render(request):
        context = {"request": request, "mainViewURL": f"/html/dataset/{ds_id}"}
        return templates.TemplateResponse(request, "root.html", context)
    else:
        dataset = await rest_api.get_dataset(ds_id, session)
        statement = select(models.Dataset).where(models.Dataset.id == ds_id)
        ds = session.exec(statement).first()
        context = {
            "request": request,
            "dataset_id": ds_id,
            "dataset": dataset,
            "meta_data": dataset.all_meta_data,
            "ds": ds,
        }
        return templates.TemplateResponse(request, "components/dataset_view.html", context=context)


@router.delete("/dataset/{ds_id}", response_class=HTMLResponse)
async def delete_dataset(request: Request, ds_id: int, session: Session = Depends(models.get_db)):
    await rest_api.delete_dataset(ds_id, session)
    return templates.TemplateResponse(
        request, "components/redirect_home.html", context={"request": request}
    )


@router.get("/dataset/{ds_id}/subjects", response_class=HTMLResponse)
async def get_subjects(request: Request, ds_id: int, session: Session = Depends(models.get_db)):
    if needs_full_page_render(request):
        context = {"request": request, "mainViewURL": f"/html/dataset/{ds_id}"}
        return templates.TemplateResponse(request, "root.html", context)
    else:
        subjects = await rest_api.get_subjects(ds_id, session)
        df = pd.DataFrame([subject.all_meta_data for subject in subjects.values()])
        if df.empty:
            return "No subjects found"
        columns = df.columns.tolist()
        if ("session_id" in df.columns.tolist()) and df["session_id"].any():
            df["session_id"] = df[["participant_id", "session_id"]].apply(
                lambda x: to_session_url(x["participant_id"], x["session_id"], ds_id), axis=1
            )
            columns.remove("session_id")
        df["participant_id"] = df["participant_id"].apply(to_subject_url, ds_id=ds_id)
        columns.remove("participant_id")

        context = {
            "df": df.astype(str).to_json(orient="records", default_handler=str),
            "columns": columns,
            "show_sessions": (("session_id" in df.columns.tolist()) and df["session_id"].any()),
            "ds_id": ds_id,
            "s_id": "",
            "ses_id": "",
            "request": request,
        }
        return templates.TemplateResponse(request, "components/table.html", context)


@router.get("/dataset/{ds_id}/subject/{s_id}", response_class=HTMLResponse)
async def get_subject(
    request: Request, ds_id: int, s_id: str, session: Session = Depends(models.get_db)
):
    if needs_full_page_render(request):
        context = {"request": request, "mainViewURL": f"/html/dataset/{ds_id}/subject/{s_id}"}
        return templates.TemplateResponse(request, "root.html", context)
    else:
        dataset = await rest_api.get_dataset(ds_id, session)
        subject = await rest_api.get_subject(ds_id, s_id, session)
        return templates.TemplateResponse(
            request,
            "components/subject_view.html",
            context={
                "request": request,
                "dataset": dataset,
                "ds_id": ds_id,
                "meta_data": subject.all_meta_data,
            },
        )


@router.get("/dataset/{ds_id}/subject/{s_id}/sessions", response_class=HTMLResponse)
async def get_sessions(
    request: Request, ds_id: int, s_id: str, session: Session = Depends(models.get_db)
):
    try:
        if needs_full_page_render(request):
            context = {
                "request": request,
                "mainViewURL": f"/html/dataset/{ds_id}/subject/{s_id}/sessions",
            }
            return templates.TemplateResponse(request, "root.html", context)
        else:
            subject = await rest_api.get_subject(ds_id, s_id, session)
            df = pd.DataFrame([s.all_meta_data for s in subject.sessions.values()])
            if not len(df) > 0:
                return "No sessions found for this subject"

            if "session_id" in df.columns.tolist():
                df["participant_id"] = subject.participant_id
                df["session_id"] = df[["participant_id", "session_id"]].apply(
                    lambda x: to_session_url(x["participant_id"], x["session_id"], ds_id), axis=1
                )
                df["participant_id"] = df["participant_id"].apply(to_subject_url, ds_id=ds_id)
            columns = df.columns.tolist()
            columns.remove("participant_id")
            columns.remove("session_id")

            context = {
                "df": df.astype(str).to_json(orient="records", default_handler=str),
                "columns": columns,
                "ds_id": ds_id,
                "s_id": s_id,
                "ses_id": "",
                "show_sessions": (("session_id" in df.columns.tolist()) and df["session_id"].any()),
                "scans": False,
                "request": request,
            }
            return templates.TemplateResponse(request, "components/table.html", context)

    except Exception as e:
        return templates.TemplateResponse(
            request, "components/error.html", context={"request": request, "error": e}
        )


@router.get("/dataset/{ds_id}/subject/{s_id}/session/{ses_id}", response_class=HTMLResponse)
async def get_session(
    request: Request, ds_id: int, s_id: str, ses_id: str, session: Session = Depends(models.get_db)
):
    if needs_full_page_render(request):
        context = {
            "request": request,
            "mainViewURL": f"/html/dataset/{ds_id}/subject/{s_id}/session/{ses_id}",
        }
        return templates.TemplateResponse(request, "root.html", context)
    else:
        dataset = await rest_api.get_dataset(ds_id, session)
        ses = await rest_api.get_session(ds_id, s_id, ses_id, session)

        return templates.TemplateResponse(
            request,
            "components/session_view.html",
            context={
                "request": request,
                "dataset": dataset,
                "ds_id": ds_id,
                "meta_data": ses.all_meta_data,
            },
        )


async def _scans(ds_id, s_id, ses_id, session):
    if ses_id:
        return await rest_api.get_session_scans(ds_id, s_id, ses_id, session)
    return await rest_api.get_subject_scans(ds_id, s_id, session)


@router.get("/dataset/{ds_id}/subject/{s_id}/session/{ses_id}/scans", response_class=HTMLResponse)
@router.get("/dataset/{ds_id}/subject/{s_id}/scans", response_class=HTMLResponse)
async def get_scans(
    request: Request,
    ds_id: int,
    s_id: str,
    ses_id: str = "",
    session: Session = Depends(models.get_db),
):
    if needs_full_page_render(request):
        return templates.TemplateResponse(request, "root.html", {"mainViewURL": request.url.path})
    scans = await _scans(ds_id, s_id, ses_id, session)
    if not scans:
        return "No scans found for this subject"

    rows = []
    for scan in scans.values():
        row = scan.all_meta_data
        for key in ("files", "metadata_files"):
            row[key] = to_file_url(ds_id, s_id, ses_id, scan.name, row[key])
        row.pop("_table_tsv", None)
        row.pop("table", None)
        rows.append(row)
    df = pd.DataFrame(rows)
    hidden = {
        "name",
        "table",
        "participant_id",
        "session_id",
        "files",
        "metadata_files",
    }
    context = {
        "df": df.astype(str).to_json(orient="records", default_handler=str),
        "columns": [column for column in df if column not in hidden],
        "ds_id": ds_id,
        "s_id": s_id,
        "ses_id": ses_id,
        "scans": True,
    }
    return templates.TemplateResponse(request, "components/table.html", context)


@router.get(
    "/dataset/{ds_id}/subject/{s_id}/session/{ses_id}/scans_view", response_class=HTMLResponse
)
@router.get("/dataset/{ds_id}/subject/{s_id}/scans_view", response_class=HTMLResponse)
def get_scans_view(
    request: Request,
    ds_id: int,
    s_id: str,
    ses_id: str = "",
    session: Session = Depends(models.get_db),
):
    if needs_full_page_render(request):
        return templates.TemplateResponse(request, "root.html", {"mainViewURL": request.url.path})
    scans = overview.visit(session, ds_id, s_id, ses_id)
    folder = Path(session.get(models.Dataset, ds_id).folder).resolve()
    image_extensions = {".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff"}
    context = {
        "ds_id": ds_id,
        "s_id": s_id,
        "ses_id": ses_id,
        "scans": [],
        "images": [],
        "tables": [],
    }
    for scan in scans.values():
        if scan.files:
            path = Path(scan.files[0])
            entry = {"name": scan.name, "fname": path.name, "layers": []}
            if path.suffix.lower() in image_extensions:
                context["images"].append(entry)
            elif path.name.endswith((".nii", ".nii.gz")):
                reader = overview.header(path)
                entry["dims"] = reader.GetSize()
                entry["large"] = overview.volume_size(reader) > overview.MAX_VOLUME
                if not entry["large"]:
                    entry["layers"] = [
                        layer.relative_to(folder).as_posix()
                        for layer in overview.overlays(folder, path, reader)
                    ]
                context["scans"].append(entry)
        if not scan.table.empty:
            context["tables"].append(
                {"name": scan.name, "table": scan.table.head(20).to_html(index=False, escape=True)}
            )
    return templates.TemplateResponse(request, "components/scans.html", context)


@router.get("/dataset/{ds_id}/edit", response_class=HTMLResponse)
async def edit_dataset_form(
    request: Request, ds_id: int, session: Session = Depends(models.get_db)
):
    record = session.get(models.Dataset, ds_id)
    return templates.TemplateResponse(
        request,
        "components/edit_dataset.html",
        {"dataset": record, "can_remove": access.allowed(session, record.project_id, "owner")},
    )


@router.post("/dataset/{ds_id}/edit", response_class=HTMLResponse)
def edit_dataset(
    request: Request,
    ds_id: int,
    name: str = Form(min_length=1, max_length=150),
    description: str = Form("", max_length=2000),
    session: Session = Depends(models.get_db),
):
    """Edit only catalogue fields. Preserve the study description on disk."""
    dataset = session.get(models.Dataset, ds_id)
    dataset.name = name
    dataset.description = description
    session.add(dataset)
    session.commit()
    return templates.TemplateResponse(request, "components/redirect_home.html", {})
