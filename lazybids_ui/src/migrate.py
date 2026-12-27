"""Adopt the pre-project catalogue without granting access to old datasets."""

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, Integer, String, inspect
from sqlmodel import Session, SQLModel, select

from .access import Project


def upgrade(engine):
    with engine.begin() as conn:
        context = MigrationContext.configure(conn)
        revision = context.get_current_revision()
        if revision == "workspace_2":
            return
        if revision == "workspace_1":
            ops = Operations(context)
            ops.add_column("snapshot", Column("preserved_id", Integer, nullable=True))
            ops.execute("UPDATE alembic_version SET version_num='workspace_2'")
            return
        if revision:
            raise RuntimeError(f"Unsupported catalogue revision {revision}")
        inspector = inspect(conn)
        if inspector.has_table("dataset"):
            columns = {c["name"] for c in inspector.get_columns("dataset")}
            ops = Operations(context)
            for column in (
                Column("project_id", Integer, server_default="1", nullable=False),
                Column("storage", String, server_default="linked", nullable=False),
            ):
                if column.name not in columns:
                    ops.add_column("dataset", column)
        SQLModel.metadata.create_all(conn)
        with Session(conn) as db:
            if not db.exec(select(Project)).first():
                db.add(Project(name="Default"))
                db.commit()
        with Operations.context(context) as ops:
            ops.execute(
                "CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) PRIMARY KEY)"
            )
            ops.execute("INSERT INTO alembic_version VALUES ('workspace_2')")
