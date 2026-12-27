import subprocess
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from lazybids.connection import Connection

from lazybids import Dataset


def test_catalogue(client, tmp_path):
    assert [r["name"] for r in client.get("/api/datasets").json()] == ["flat", "study"]
    assert "subjects" not in client.get("/api/dataset/1").json()
    assert "sessions" not in client.get("/api/dataset/2/subjects").json()["sub-01"]
    assert "scans" not in client.get("/api/dataset/2/subjects/sub-01/sessions").json()["ses-B"]
    assert client.delete("/api/dataset/1").json() == {"status": "success"}
    assert (tmp_path / "flat/dataset_description.json").exists()
    assert client.delete("/api/dataset/1").status_code == 404
    assert client.get("/api/dataset/1").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "1/subjects/missing",
        "1/subjects/sub-01/scans/missing",
        "2/subjects/sub-01/sessions/missing",
        "2/subjects/sub-01/sessions/ses-A/scans/missing",
        "1/subject/sub-01/scan/sub-01_T1w/files/missing",
    ],
)
def test_not_found(client, path):
    assert client.get("/api/dataset/" + path).status_code == 404


def test_openapi(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert "delete" in paths["/api/dataset/{ds_id}"]
    assert client.get("/scalar").status_code == 200
    assert client.get("/api/dataset/abc").status_code == 422


@pytest.mark.parametrize(
    "path,content",
    [
        ("datasets", "empty_card_1"),
        ("dataset_card/1", "flat"),
        ("dataset/2", "study"),
        ("dataset/2/subjects", "sub-01"),
        ("dataset/1/subject/sub-01/scans", "sub-01_T1w"),
        ("dataset/1/subject/sub-01/sessions", "No sessions"),
        ("dataset/2/subject/sub-01", "sub-01"),
        ("dataset/2/subject/sub-01/sessions", "ses-A"),
        ("dataset/2/subject/sub-01/session/ses-A", "ses-A"),
        ("dataset/2/subject/sub-01/session/ses-A/scans", "T1w"),
        ("dataset/2/subject/sub-01/session/ses-A/scans_view", "duration"),
    ],
)
def test_fragments(client, path, content):
    response = client.get("/html/" + path, headers={"HX-Request": "true"})
    assert response.status_code == 200
    assert content in response.text
    assert "<!doctype" not in response.text


@pytest.mark.parametrize(
    "headers", [{}, {"HX-Request": "true", "HX-History-Restore-Request": "true"}]
)
def test_full_page(client, headers):
    assert 'hx-get="/html/dataset/1"' in client.get("/html/dataset/1", headers=headers).text


@pytest.mark.parametrize("data", [{}, {"folder": "abc", "DatabaseID": "ds123"}])
def test_one_source_required(client, data):
    assert client.post("/html/datasets/create", data={"name": "bad", **data}).status_code == 422


@pytest.mark.parametrize("version,failed", [("latest", False), ("1.0.1", False), ("latest", True)])
def test_job_lifecycle(client, monkeypatch, version, failed):
    from lazybids_ui.src import models

    calls = []

    def download(dataset, target_dir, tag):
        calls.append((dataset, tag))
        if failed:
            raise OSError()

    monkeypatch.setattr(models.openneuro, "download", download)
    data = {"name": "demo", "DatabaseID": "ds000001", "Version": version}
    assert client.post("/html/datasets/create", data=data).status_code == 200
    assert calls == [("ds000001", None if version == "latest" else version)]
    job = client.get("/api/datasets").json()[-1]["taskID"]
    assert client.get("/job_status/" + job).json()["status"] == ("FAILURE" if failed else "SUCCESS")
    assert client.get("/job_status/unknown").json()["status"] == "Not found"


@given(st.from_regex("[A-Za-z0-9]{1,20}", fullmatch=True))
def test_file_links(app, label):
    from lazybids_ui.src.html_api import to_file_url

    fname = f"sub-{label}_T1w.nii.gz"
    link = to_file_url(1, "sub-01", None, "scan", [Path("anat") / fname])
    assert f"/scan/scan/files/{fname}'" in link
    assert "anat/" not in link


def test_real_client(server, tmp_path):
    remote = Connection(server)
    flat = remote.get_dataset(ds_id=1)
    scan = flat.subjects["sub-01"].scans["sub-01_T1w"]
    assert not scan._loaded
    np.testing.assert_array_equal(scan.numpy.ravel(), np.arange(60))
    scan.unload()
    assert scan.numpy.max() == 59
    study = remote.get_dataset(ds_name="study")
    session = study.subjects["sub-01"].sessions["ses-B"]
    assert session.scans["sub-01_ses-B_task-demo_events"].table.duration.tolist() == [0.5, 0.25]
    name = "sub-01_ses-B_T1w"
    local = Dataset.from_folder(tmp_path / "study").subjects["sub-01"].sessions["ses-B"].scans[name]
    direct = remote.get_scan(2, "sub-01", "ses-B", name)
    assert direct.fields == local.fields
    np.testing.assert_array_equal(direct.numpy, local.numpy)
    direct.download(tmp_path)
    assert direct.files[0].read_bytes() == local.files[0].read_bytes()
    assert direct.metadata_files[0].read_bytes() == Path(local.metadata_files[0]).read_bytes()


@pytest.mark.browser
def test_browser(server):
    subprocess.run(["node", "tests/browse.mjs", server], check=True, timeout=30)


def test_zip_and_icon(client):
    from io import BytesIO
    from zipfile import ZipFile

    from PIL import Image

    archive = BytesIO()
    with ZipFile(archive, "w") as z:
        z.writestr("dataset_description.json", '{"Name":"Archive","BIDSVersion":"1.9.0"}')
        z.writestr("sub-01/anat/sub-01_T1w.json", "{}")
    icon = BytesIO()
    Image.new("RGB", (4, 4), "red").save(icon, "PNG")
    files = {"zipfile": ("sample.zip", archive.getvalue()), "icon": ("icon.png", icon.getvalue())}
    result = client.post("/html/datasets/create", data={"name": "zip"}, files=files)
    assert result.status_code == 200
    assert client.get("/api/dataset/3").json()["name"] == "Archive"
    assert "data:image/png;base64," in client.get("/html/dataset_card/3").text


@pytest.mark.parametrize("key", ["zipfile", "icon"])
def test_invalid_upload(client, key):
    result = client.post(
        "/html/datasets/create", data={"name": "bad"}, files={key: ("bad", b"invalid")}
    )
    assert result.status_code == 422
    assert len(client.get("/api/datasets").json()) == 2


def test_copy_dataset(client, tmp_path):
    source = tmp_path / "study"
    data = {"name": "copied", "folder": str(source), "CopyFolder": "on"}
    assert client.post("/html/datasets/create", data=data).status_code == 200
    copy = Path(client.get("/api/datasets").json()[-1]["folder"])
    assert copy != source
    assert (copy / "participants.tsv").read_bytes() == (source / "participants.tsv").read_bytes()


def test_zip_rejects_parent_paths(app, tmp_path):
    from io import BytesIO
    from zipfile import ZipFile

    from fastapi import HTTPException
    from lazybids_ui.src.models import extract_dataset

    archive = BytesIO()
    with ZipFile(archive, "w") as z:
        z.writestr("dataset_description.json", "{}")
        z.writestr("../outside.txt", "invalid")
    with pytest.raises(HTTPException, match="Invalid archive path"):
        extract_dataset(archive, tmp_path / "import")
    assert not list(tmp_path.iterdir())


def test_zip_capacity(app, monkeypatch):
    from fastapi import HTTPException
    from lazybids_ui.src.models import check_zip_size

    gib = 2**30
    monkeypatch.delenv("LAZYBIDS_MAX_ZIP_GIB", raising=False)
    check_zip_size(95 * gib, free=100 * gib)
    with pytest.raises(HTTPException) as full:
        check_zip_size(95 * gib + 1, free=100 * gib)
    assert full.value.status_code == 507

    monkeypatch.setenv("LAZYBIDS_MAX_ZIP_GIB", "20")
    check_zip_size(20 * gib, free=100 * gib)
    with pytest.raises(HTTPException) as limited:
        check_zip_size(20 * gib + 1, free=100 * gib)
    assert limited.value.status_code == 413
