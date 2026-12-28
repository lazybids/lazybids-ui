"""Authenticated session previews. Resolve files only through the project index."""

import csv
import math
import zlib
from pathlib import Path

import numpy as np
import SimpleITK as sitk
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlmodel import Session

from . import models, signals

router = APIRouter()
DB = Depends(models.get_db)
MAX_VOLUME = 128 * 1024**2
PREVIEW_ERRORS = (
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    OSError,
    EOFError,
    RuntimeError,
    OverflowError,
    csv.Error,
    zlib.error,
)


def visit(db, ds_id, subject, session):
    item = db.get(models.Dataset, ds_id)
    if item.state and item.state != models.JobStatus.SUCCESS:
        raise HTTPException(409, "Import not ready")
    node = models.get_ds(item.folder).subjects.get(subject)
    if node and session:
        node = node.sessions.get(session)
    if not node:
        raise HTTPException(404)
    return node.scans


def header(path):
    reader = sitk.ImageFileReader()
    reader.SetFileName(str(path))
    reader.ReadImageInformation()
    return reader


def volume_size(reader):
    # Conservative decoded size, including floating point data.
    return math.prod(reader.GetSize()) * reader.GetNumberOfComponents() * 8


def run_name(name):
    parts = [s for s in name.split("_") if s.startswith(("task-", "run-", "acq-", "dir-", "echo-"))]
    return " · ".join(parts) or "Unspecified run"


def describe(scan, path, group, offset):
    fields = scan.fields
    if scan.name.endswith("_events"):
        group["events"].extend(signals.events(path))
    elif scan.name.endswith(("_physio", "_stim")):
        group["tracks"].extend(signals.physiology(path, fields))
    elif path.suffix.lower() == ".edf":
        previous = group.get("channels", 0)
        first = max(0, offset - previous)
        limit = max(0, offset + 4 - previous - first)
        traces, count, length, annotations = signals.edf(
            path, first, signals.number(fields.get("LazyBIDSStartTime", 0)), limit
        )
        group.setdefault("annotations", []).extend(annotations)
        for track in traces:
            track["label"] = fields.get("modality", "").upper() + " " + track["label"]
        group["tracks"].extend(traces)
        group.update(channels=previous + count, seconds=max(group.get("seconds", 0), length))
    elif scan.name.endswith("_bold"):
        reader = header(path)
        dims = reader.GetSize()
        if len(dims) != 4:
            raise ValueError("Expected 4D BOLD")
        tr = signals.number(fields["RepetitionTime"])
        if tr <= 0 or "VolumeTiming" in fields:
            raise ValueError("Missing or irregular timing")
        group["bold"].append({"name": scan.name, "frames": dims[3], "tr": tr})


@router.get("/api/v1/datasets/{ds_id}/overview")
def overview(
    ds_id: int,
    subject: str,
    session: str = "",
    offset: int = Query(0, ge=0, le=2048),
    db: Session = DB,
):
    scans = visit(db, ds_id, subject, session)
    groups = {}
    warnings = []
    candidates = []
    for scan in scans.values():
        for file in scan.files + scan.metadata_files:
            path = Path(file)
            if (
                path.suffix.lower() == ".edf"
                or (
                    scan.name.endswith(("_events", "_stim", "_physio"))
                    and path.name.endswith((".tsv", ".tsv.gz"))
                )
                or (scan.name.endswith("_bold") and path.name.endswith((".nii", ".nii.gz")))
            ):
                candidates.append((scan, path))
    for scan, path in sorted(candidates, key=lambda pair: pair[0].name)[:12]:
        key = run_name(scan.name)
        if key == "Unspecified run":
            key = scan.name + " · independent clock"
        if path.suffix.lower() == ".edf" and "LazyBIDSStartTime" not in scan.fields:
            key = scan.name + " · independent clock"
        group = groups.setdefault(key, {"name": key, "events": [], "tracks": [], "bold": []})
        try:
            describe(scan, path, group, offset)
        except PREVIEW_ERRORS:
            warnings.append(f"{scan.name[:100]} · preview unavailable")
    if len(candidates) > 12:
        warnings.append("First 12 recordings only")
    return {"runs": list(groups.values()), "warnings": warnings, "window": signals.SECONDS}


def compatible(base, mask):
    return (
        base.GetDimension() == mask.GetDimension() == 3
        and base.GetSize() == mask.GetSize()
        and mask.GetNumberOfComponents() == 1
        and mask.GetPixelID()
        in (
            sitk.sitkUInt8,
            sitk.sitkInt8,
            sitk.sitkUInt16,
            sitk.sitkInt16,
            sitk.sitkInt32,
            sitk.sitkUInt32,
        )
        and all(
            np.allclose(getattr(base, key)(), getattr(mask, key)(), atol=1e-4, rtol=0)
            for key in ["GetDirection", "GetSpacing", "GetOrigin"]
        )
    )


def overlays(folder, base, reader=None):
    """Native-space derivatives for the same subject and visit, in a matching grid."""
    root = Path(folder).resolve()
    if not base.resolve().is_relative_to(root):
        return []
    relative = base.resolve().relative_to(root)
    prefix = base.name.split("_")[0] + "_"
    if relative.parent.parent.name.startswith("ses-"):
        prefix += relative.parent.parent.name + "_"
    item = reader or header(base)
    if item.GetDimension() != 3:
        return []
    found = []
    derivatives = root / "derivatives"
    if not derivatives.is_dir() or derivatives.is_symlink():
        return []
    for pipeline in sorted(derivatives.iterdir()):
        folder = pipeline / relative.parent
        if folder.is_symlink() or folder.resolve() != folder or not folder.is_dir():
            continue
        for path in sorted(folder.glob(prefix + "*")):
            if path.is_symlink() or not path.name.endswith(
                ("_dseg.nii.gz", "_dseg.nii", "_mask.nii.gz", "_mask.nii")
            ):
                continue
            # A matching array shape alone cannot disambiguate different acquisitions.
            source_entities = set(base.name.split("_"))
            entities = [
                e for e in path.name.split("_") if e.startswith(("run-", "acq-", "echo-", "space-"))
            ]
            if any(e not in source_entities for e in entities):
                continue
            try:
                mask = header(path)
                if volume_size(mask) <= MAX_VOLUME and compatible(item, mask):
                    found.append(path)
            except RuntimeError:
                continue
    return found


@router.get("/api/v1/datasets/{ds_id}/overlay")
def overlay(ds_id: int, subject: str, scan: str, layer: str, session: str = "", db: Session = DB):
    source = visit(db, ds_id, subject, session).get(scan)
    if source and source.files and str(source.files[0]).endswith((".nii", ".nii.gz")):
        root = Path(db.get(models.Dataset, ds_id).folder).resolve()
        for path in overlays(root, Path(source.files[0])):
            if path.relative_to(root).as_posix() == layer:
                return FileResponse(path, media_type="application/octet-stream")
    raise HTTPException(404)
