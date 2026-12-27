"""Count logical bytes once per file name and effective bytes once per inode."""

import stat
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import update
from sqlmodel import select

from . import access, models


def lock_project(db, project_id):
    # A row write serializes quota checks on PostgreSQL and on SQLite.
    db.execute(
        update(access.Project)
        .where(access.Project.id == project_id)
        .values(name=access.Project.name)
    )
    return db.get(access.Project, project_id, populate_existing=True)


def measure(folder, seen):
    root = Path(folder)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Missing or linked root")
    full = effective = exclusive = 0
    links = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Unsupported file")
            full += info.st_size
            key = info.st_dev, info.st_ino
            if key not in seen:
                effective += info.st_size
                seen.add(key)
            # All names of a duplicated file may belong to this same dataset.
            links[key] = links.get(key, 0) + 1
            if links[key] == info.st_nlink:
                exclusive += info.st_size
    return {"full_bytes": full, "effective_bytes": effective, "exclusive_bytes": exclusive}


def usage(db, project, *, include_linked=False):
    sizes = {}
    seen = set()
    used = 0
    complete = True
    rows = db.exec(
        select(models.Dataset)
        .where(models.Dataset.project_id == project.id)
        .order_by(models.Dataset.id)
    )
    for row in rows:
        managed = row.storage == "managed"
        if not managed and not include_linked:
            continue
        try:
            if not db.info["user"].local:
                access.check_tree(row.folder, managed)
            size = measure(row.folder, seen if managed else set())
        except (HTTPException, OSError, ValueError):
            if managed:
                complete = False
            sizes[row.id] = None
            continue
        sizes[row.id] = size
        if managed:
            used += size["effective_bytes"]
    detached = 0
    for folder in db.exec(
        select(access.DetachedStorage.folder).where(access.DetachedStorage.project_id == project.id)
    ):
        try:
            if not Path(folder).exists():
                continue
            if not db.info["user"].local:
                access.check_tree(folder, True)
            detached += measure(folder, seen)["effective_bytes"]
        except (HTTPException, OSError, ValueError):
            complete = False
    used += detached
    limit = project.budget_bytes
    return {
        "used_bytes": used,
        "detached_bytes": detached,
        "budget_bytes": limit,
        "complete": complete,
        "datasets": sizes,
        "remaining_bytes": None if limit is None or not complete else max(0, limit - used),
    }


def check_budget(db, project, additional):
    if project.budget_bytes is None:
        return
    if additional is None:
        raise HTTPException(409, "Unknown download size. Import a ZIP under this project budget.")
    report = usage(db, project)
    if not report["complete"]:
        raise HTTPException(409, "Managed storage cannot be measured")
    if additional > report["remaining_bytes"]:
        raise HTTPException(507, "Project storage budget exceeded")


def readable(size):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if size < 1024:
            break
        size /= 1024
    return f"{size:,.2f} {unit}" if unit != "B" else f"{size} B"
