"""Offline recovery tasks. Stop application workers before running."""

import argparse

from sqlmodel import Session, select

from .src import access, models
from .src.identity import setting


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    owner = commands.add_parser(
        "bootstrap-owner", help="Assign a first owner to a migrated project"
    )
    owner.add_argument("project", type=int)
    owner.add_argument("subject")
    commands.add_parser("recover-jobs", help="Mark interrupted OpenNeuro jobs for explicit retry")
    args = parser.parse_args()
    with Session(models.engine) as db:
        if args.action == "bootstrap-owner":
            issuer = setting("ISSUER").rstrip("/")
            project = db.get(access.Project, args.project)
            if (
                not project
                or db.exec(
                    select(access.Membership).where(
                        access.Membership.project_id == args.project,
                        access.Membership.issuer == issuer,
                        access.Membership.role == "owner",
                    )
                ).first()
            ):
                parser.error("Unknown project or existing owner")
            db.add(
                access.Membership(
                    project_id=args.project, issuer=issuer, subject=args.subject, role="owner"
                )
            )
            db.add(
                access.Audit(
                    issuer=issuer,
                    actor="maintenance",
                    action=args.action,
                    project_id=args.project,
                    target=args.subject,
                )
            )
        else:
            for row in db.exec(
                select(models.Dataset).where(
                    models.Dataset.state.in_([models.JobStatus.PENDING, models.JobStatus.RUNNING])
                )
            ):
                if row.OpenNeuroID and row.storage == "managed":
                    row.state = models.JobStatus.FAILURE
                    db.add(row)
                    db.add(
                        access.Audit(
                            issuer="local",
                            actor="maintenance",
                            action=args.action,
                            project_id=row.project_id,
                            dataset_id=row.id,
                        )
                    )
        db.commit()


if __name__ == "__main__":
    main()
