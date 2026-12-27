"""Project memberships are resolved on every request, independently of the image cache."""

import os
import time
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import BigInteger
from sqlmodel import Field, SQLModel, select

ROLES = ("viewer", "researcher", "curator", "owner")


class Project(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    budget_bytes: int | None = Field(default=None, sa_type=BigInteger)


class DetachedStorage(SQLModel, table=True):
    """Managed folders still on disk after their catalogue entry is removed."""

    id: int | None = Field(default=None, primary_key=True)
    project_id: int
    folder: str


class Membership(SQLModel, table=True):
    project_id: int = Field(primary_key=True, foreign_key="project.id")
    issuer: str = Field(primary_key=True)
    subject: str = Field(primary_key=True)
    role: str
    expires: int | None = None


class Audit(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    timestamp: int = Field(default_factory=lambda: int(time.time()))
    issuer: str
    actor: str
    action: str
    project_id: int | None = None
    dataset_id: int | None = None
    target: str = ""


class Snapshot(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    dataset_id: int = Field(index=True)
    project_id: int
    created: int = Field(default_factory=lambda: int(time.time()))
    actor: str
    label: str
    inventory: str
    manifest_sha256: str | None = None
    preserved_id: int | None = None
    parent_id: int | None = None
    removed: bool = False


def grants(db, user):
    # Keep issuers and group identifiers separate, even when names match user IDs.
    direct = (Membership.issuer == user.issuer) & (Membership.subject == user.subject)
    team = (Membership.issuer == "group:" + user.issuer) & Membership.subject.in_(user.groups)
    roles = {}
    for member in db.exec(select(Membership).where(direct | team)):
        if member.expires is not None and member.expires <= time.time():
            continue
        if member.role not in ROLES:
            continue
        previous = roles.get(member.project_id, "viewer")
        roles[member.project_id] = max(previous, member.role, key=ROLES.index)
    return roles


def allowed(db, project_id, minimum):
    if db.info["user"].local:
        return True
    role = db.info["roles"].get(project_id)
    return role in ROLES and ROLES.index(role) >= ROLES.index(minimum)


def audit(db, action, project_id=None, dataset_id=None, target=""):
    user = db.info["user"]
    db.add(
        Audit(
            issuer=user.issuer,
            actor=user.subject,
            action=action,
            project_id=project_id,
            dataset_id=dataset_id,
            target=target,
        )
    )


def require(db, project_id, minimum, dataset_id=None):
    if not allowed(db, project_id, minimum):
        audit(db, "denied", project_id, dataset_id)
        db.commit()
        raise HTTPException(404, "Resource not found")


def check_tree(folder, managed):
    """Only operator-configured roots can be read in shared mode."""
    key = "LAZYBIDS_DATA_PATH" if managed else "LAZYBIDS_READ_ROOT"
    base = os.getenv(key)
    root = Path(folder).resolve()
    if not base or not root.is_relative_to(Path(base).resolve()) or not root.is_dir():
        raise HTTPException(403, "Storage location unavailable")
    if any(p.is_symlink() for p in root.rglob("*")):
        raise HTTPException(403, "Linked files are not allowed")
    return root
