"""Only managed, verified snapshots may supply hard links."""

import json
import os
import re
import shutil
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException
from sqlmodel import select

from . import access, models, storage
from .access import Snapshot


def root(db):
    base = os.getenv("LAZYBIDS_DATA_PATH")
    if not base and not db.info["user"].local:
        raise HTTPException(503, "Managed storage is not configured")
    return Path(base or "data").resolve()


def managed_tree(db, version):
    copy = db.get(models.Dataset, version.preserved_id)
    if not copy or copy.storage != "managed" or copy.project_id != version.project_id:
        raise HTTPException(409, "Invalid preserved dataset")
    path = Path(copy.folder)
    if (
        path.parent != root(db)
        or path.is_symlink()
        or not path.is_dir()
        or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", path.name)
    ):
        raise HTTPException(409, "Unsafe version directory")
    return copy, path


def reusable(db, source, wanted):
    versions = db.exec(
        select(Snapshot)
        .where(
            Snapshot.dataset_id == source.id,
            Snapshot.project_id == source.project_id,
            Snapshot.preserved_id.is_not(None),
        )
        .order_by(Snapshot.id.desc())
        .execution_options(yield_per=1)
    )
    links = {}
    for version in versions:
        _, tree = managed_tree(db, version)
        for entry in json.loads(version.inventory)["files"]:
            digest = entry["sha256"]
            if digest in wanted and digest not in links:
                path = tree / entry["path"]
                if path.resolve() != path or not path.is_relative_to(tree) or not path.is_file():
                    raise HTTPException(409, "Unsafe preserved file")
                # Legacy writable copies stay independent.
                if not path.stat().st_mode & 0o222:
                    links[digest] = path
        if len(links) == len(wanted):
            break
    return links


def preserve(db, source, label, inventory, verify):
    base = root(db)
    if base.is_relative_to(Path(source.folder).resolve()):
        raise HTTPException(422, "Version storage must be outside the study")
    base.mkdir(parents=True, exist_ok=True)
    files = inventory["files"]
    wanted = {f["sha256"]: f["bytes"] for f in files}
    links = reusable(db, source, wanted)
    extra = sum(size for digest, size in wanted.items() if digest not in links)
    storage.check_budget(db, db.get(access.Project, source.project_id), extra)
    if extra > shutil.disk_usage(base).free * 95 // 100:
        raise HTTPException(507, "Insufficient space for this version")
    destination = base / str(uuid.uuid4())
    with TemporaryDirectory(dir=base) as staging:
        tree = Path(staging) / "study"
        tree.mkdir()
        for entry in files:
            path = tree / entry["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            digest = entry["sha256"]
            if digest in links:
                try:
                    os.link(links[digest], path)
                except OSError as exc:
                    raise HTTPException(
                        409, "Managed storage could not create a hard link"
                    ) from exc
            else:
                shutil.copyfile(Path(source.folder) / entry["path"], path, follow_symlinks=False)
                if path.is_symlink():
                    raise HTTPException(409, "Source became a link")
                path.chmod(0o400)
                links[digest] = path
        if verify(tree) != inventory:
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
        access.audit(db, "preserve", source.project_id, source.id, target=str(copy.id))
        tree.rename(destination)
    return copy


def remove(db, source, snapshot_id, verify):
    access.require(db, source.project_id, "owner", source.id)
    storage.lock_project(db, source.project_id)
    version = db.get(Snapshot, snapshot_id)
    if (
        not version
        or version.removed
        or version.dataset_id != source.id
        or version.project_id != source.project_id
    ):
        raise HTTPException(404)
    trash = None
    if version.preserved_id:
        copy, tree = managed_tree(db, version)
        if db.exec(select(Snapshot.id).where(Snapshot.dataset_id == copy.id)).first():
            raise HTTPException(409, "This version has its own history")
        for other in db.exec(select(models.Dataset).where(models.Dataset.id != copy.id)):
            path = Path(other.folder).resolve()
            if path.is_relative_to(tree) or tree.is_relative_to(path):
                raise HTTPException(409, "Another dataset overlaps this version")
        try:
            storage.measure(tree, set())
            matches = verify(tree) == json.loads(version.inventory)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "Unable to verify preserved tree") from exc
        if not matches:
            raise HTTPException(409, "Preserved files changed. Inspect before deleting.")
        trash = tree.with_name(".removed-" + tree.name)
        db.delete(copy)
        models.get_ds.cache_clear()
    # Keep a lightweight node so branching and IDs survive pruning.
    version.removed = True
    version.preserved_id = None
    version.inventory = "{}"
    version.manifest_sha256 = None
    access.audit(db, "snapshot.delete", source.project_id, source.id, target=str(snapshot_id))
    db.flush()
    if trash:
        tree.rename(trash)
    try:
        db.commit()
    except Exception:
        if trash:
            trash.rename(tree)
        raise
    if trash:
        shutil.rmtree(trash)


def checksum_file(inventory):
    """Portable GNU sha256sum binary records in UTF-8 path order."""
    lines = []
    for entry in sorted(inventory["files"], key=lambda item: item["path"]):
        name = entry["path"]
        escaped = name.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
        prefix = "\\" if name != escaped else ""
        lines.append(f"{prefix}{entry['sha256']} *{escaped}\n")
    return "".join(lines).encode("utf-8")
