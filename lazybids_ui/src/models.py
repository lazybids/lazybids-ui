import errno
import functools
import os
import shutil
import uuid
from enum import Enum
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Optional
from zipfile import BadZipFile, ZipFile

import lazybids
import openneuro
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Field, Session, SQLModel, create_engine, select

from lazybids_ui.src.random_image import generateCharacter

from . import access, migrate
from .identity import identify

load_dotenv()
engine = create_engine(os.getenv("LAZYBIDS_DATABASE_URL", "sqlite:///database.db"))


@functools.lru_cache(maxsize=int(os.getenv("DATASET_CACHE_SIZE", "8")))
def get_ds(folder):
    ds = lazybids.Dataset.from_folder(folder, load_scans_in_memory=False)
    return ds


def get_db(request: Request, user=Depends(identify)):
    with Session(engine) as session:
        session.info.update(user=user, roles=access.grants(session, user))
        params = request.path_params
        if "ds_id" in params:
            try:
                ds_id = int(params["ds_id"])
            except ValueError:
                raise HTTPException(422, "Invalid dataset ID")
            record = session.get(Dataset, ds_id)
            if not record:
                raise HTTPException(404, "Dataset not found")
            minimum = "researcher"
            if request.method == "DELETE":
                minimum = "owner"
            elif request.method == "POST" or request.url.path.endswith("/edit"):
                minimum = "curator"
            elif request.scope["endpoint"].__name__ == "dataset_card":
                minimum = "viewer"
            access.require(session, record.project_id, minimum, ds_id)
            if not user.local and request.method != "DELETE":
                access.check_tree(record.folder, record.storage == "managed")
            access.audit(
                session,
                request.method + " " + request.scope["route"].path,
                record.project_id,
                ds_id,
            )
            session.commit()
        yield session


class JobStatus(Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


def openneuro_download_task(database_id: str, version: str, data_dir: str, job_id: str):
    with Session(engine) as session:
        row = session.exec(select(Dataset).where(Dataset.taskID == job_id)).first()
        if not row or row.state != JobStatus.PENDING:
            return
        update_job_status(session, job_id, JobStatus.RUNNING)
        try:
            tag = None if version == "latest" else version
            openneuro.download(dataset=database_id, target_dir=data_dir, tag=tag)
        except Exception:
            update_job_status(session, job_id, JobStatus.FAILURE)
        else:
            update_job_status(session, job_id, JobStatus.SUCCESS)


class Dataset(SQLModel, table=True):
    project_id: int = Field(default=1, index=True)
    storage: str = "linked"
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    folder: str
    OpenNeuroID: Optional[str]
    OpenNeuroVersion: Optional[str]
    description: Optional[str]
    icon: Optional[str]
    taskID: Optional[str]
    state: Optional[JobStatus]


def update_job_status(session: Session, job_id: str, status: JobStatus):
    statement = select(Dataset).where(Dataset.taskID == job_id)
    dataset = session.exec(statement).first()
    if dataset:
        dataset.state = status
        session.add(dataset)
        session.commit()


class DatasetCreate(BaseModel):
    name: str
    folder: Optional[str]
    DatabaseID: Optional[str]
    Version: Optional[str]
    CopyFolder: Optional[bool]
    icon: Optional[str]

    def create_dataset(self, background_tasks: BackgroundTasks, archive=None, remaining=None):
        sources = [self.folder, self.DatabaseID, archive]
        if sum(bool(source) for source in sources) != 1:
            raise HTTPException(422, "Choose one folder, OpenNeuro ID or ZIP file")

        data_dir = Path(os.getenv("LAZYBIDS_DATA_PATH", "data")) / str(uuid.uuid4())
        task_id = None
        if self.DatabaseID:
            data_dir.mkdir(parents=True)
            task_id = str(uuid.uuid4())
            background_tasks.add_task(
                openneuro_download_task,
                self.DatabaseID,
                self.Version or "latest",
                str(data_dir),
                task_id,
            )
        elif archive:
            extract_dataset(archive, data_dir, remaining)
        else:
            source = Path(self.folder).resolve()
            if not (source / "dataset_description.json").is_file():
                raise HTTPException(422, "Missing dataset_description.json")
            if self.CopyFolder:
                if data_dir.resolve().is_relative_to(source):
                    raise HTTPException(422, "Copy destination is inside the source")
                shutil.copytree(source, data_dir)
            else:
                data_dir = source

        return Dataset(
            folder=str(data_dir),
            storage="linked" if self.folder and not self.CopyFolder else "managed",
            name=self.name,
            OpenNeuroID=self.DatabaseID,
            OpenNeuroVersion=self.Version,
            taskID=task_id,
            icon=self.icon or generateCharacter(),
            state=JobStatus.PENDING if task_id else JobStatus.SUCCESS,
        )


def check_zip_size(size, free):
    limit = int(os.getenv("LAZYBIDS_MAX_ZIP_GIB", "0"))
    if limit and size > limit * 2**30:
        raise HTTPException(413, f"Uncompressed dataset exceeds {limit} GiB")
    if size > free * 95 // 100:
        raise HTTPException(507, "Insufficient disk space to extract the dataset")


def extract_dataset(archive, destination, remaining=None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with ZipFile(archive) as source, TemporaryDirectory(dir=destination.parent) as tmp:
            root = Path(tmp).resolve()
            if "dataset_description.json" not in source.namelist():
                raise HTTPException(422, "Expected dataset_description.json at ZIP root")
            size = sum(item.file_size for item in source.infolist())
            if remaining is not None and size > remaining:
                raise HTTPException(507, "Project storage budget exceeded")
            check_zip_size(size, shutil.disk_usage(root).free)
            for item in source.infolist():
                if item.is_dir():
                    continue
                path = Path(item.filename)
                if path.is_absolute() or ".." in path.parts or path.drive:
                    raise HTTPException(422, "Invalid archive path")
                target = (root / path).resolve()
                if not target.is_relative_to(root):
                    raise HTTPException(422, "Invalid archive path")
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(item) as reader, target.open("xb") as writer:
                    shutil.copyfileobj(reader, writer)
            root.rename(destination)
    except (BadZipFile, FileExistsError, NotADirectoryError) as exc:
        raise HTTPException(422, "Invalid ZIP file") from exc
    except OSError as exc:
        # Other imports may have consumed space since the initial check.
        if exc.errno == errno.ENOSPC:
            raise HTTPException(507, "Disk full during extraction") from exc
        raise


migrate.upgrade(engine)
