"""Access checks deliberately share one warm index across identities."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select


@pytest.fixture
def shared(app, client, tmp_path, monkeypatch):
    from lazybids_ui.src import identity, models
    from lazybids_ui.src.access import Membership, Project

    with Session(models.engine) as db:
        db.add(Project(name="Separate"))
        item = db.get(models.Dataset, 2)
        item.project_id = 2
        item.taskID = "private-job"
        db.add(item)
        for role in ("owner", "researcher", "curator", "viewer"):
            db.add(Membership(project_id=1, issuer="example", subject=role, role=role))
        db.commit()
    monkeypatch.setenv("LAZYBIDS_READ_ROOT", str(tmp_path))
    monkeypatch.setenv("LAZYBIDS_DATA_PATH", str(tmp_path / "managed"))

    def switch(name):
        app.dependency_overrides[identity.identify] = lambda: identity.Identity(
            "example", name, admin=name == "admin", auditor=name == "audit"
        )
        return client

    try:
        yield switch
    finally:
        app.dependency_overrides.pop(identity.identify, None)


@pytest.mark.parametrize("role", ["owner", "curator", "researcher", "viewer", "audit", "admin"])
def test_isolation(shared, role):
    client = shared(role)
    records = client.get("/api/datasets").json()
    assert [r["id"] for r in records] == ([] if role in ("admin", "audit") else [1])
    assert all("folder" not in r for r in records)
    for url in [
        "/api/dataset/2",
        "/html/dataset_card/2",
        "/html/dataset/2/edit",
        "/html/dataset/2/subjects",
        "/api/v1/datasets/2/snapshots",
        "/api/dataset/2/subject/sub-01/session/ses-B/scan/sub-01_ses-B_T1w/files/sub-01_ses-B_T1w.nii.gz",
    ]:
        assert client.get(url).status_code == 404
    assert client.get("/job_status/private-job").json()["status"] == "Not found"
    assert client.delete("/api/dataset/2").status_code == 404
    can_read = role in ("owner", "researcher", "curator")
    assert client.get("/api/dataset/1").status_code == (200 if can_read else 404)
    assert client.delete("/api/dataset/1").status_code == (200 if role == "owner" else 404)


def test_revocation(shared, tmp_path):
    from lazybids_ui.src import access, models

    client = shared("researcher")
    url = "/api/dataset/1/subject/sub-01/scan/sub-01_T1w/files/sub-01_T1w.nii.gz"
    assert client.get(url).status_code == 200
    assert str(tmp_path) not in client.get("/api/dataset/1/subjects/sub-01/scans").text
    assert models.get_ds.cache_info().hits
    body = {"project_id": 1, "subject": "researcher", "role": "revoke"}
    assert shared("owner").post("/admin/members", data=body).status_code == 200
    assert shared("researcher").get(url).status_code == 404
    with Session(models.engine) as db:
        events = db.exec(select(access.Audit)).all()
        assert {e.action for e in events} >= {"member.revoke", "denied"}
        assert all("sub-01" not in e.action for e in events)


def test_expiry_and_issuer(shared):
    from lazybids_ui.src import access, models

    with Session(models.engine) as db:
        db.add(
            access.Membership(
                project_id=1, issuer="example", subject="expired", role="owner", expires=1
            )
        )
        db.add(access.Membership(project_id=1, issuer="other", subject="expired", role="owner"))
        db.commit()
    assert shared("expired").get("/api/datasets").json() == []


def test_browser_boundary(app, client):
    assert (
        client.post("/admin/cache", headers={"Origin": "https://unrelated.invalid"}).status_code
        == 403
    )
    with TestClient(app, client=("192.0.2.1", 5000)) as remote:
        assert remote.get("/api/datasets").status_code == 403


def test_issuer_config(monkeypatch):
    from fastapi import FastAPI
    from lazybids_ui.src.identity import configure

    monkeypatch.setenv("LAZYBIDS_MODE", "oidc")
    monkeypatch.delenv("LAZYBIDS_ISSUER", raising=False)
    with pytest.raises(RuntimeError, match="ISSUER"):
        configure(FastAPI())


def test_workspace(shared):
    admin = shared("admin")
    assert admin.post("/admin/projects", data={"name": "Solar", "owner": "lead"}).status_code == 200
    assert admin.get("/api/datasets").json() == []
    assert "Solar" in shared("lead").get("/admin").text
    assert shared("lead").post("/admin/cache").status_code == 403
    assert "Recent audit events" in shared("audit").get("/admin").text


def test_snapshots_and_paging(shared):
    api = "/api/v1/datasets/1"
    client = shared("researcher")
    assert client.post(api + "/snapshots", data={"label": "v1"}).status_code == 404
    client = shared("curator")
    assert client.get(api + "/validation").json()["issues"] == []
    assert client.get(api + "/subjects?limit=1&offset=1").json()["items"][0]["id"] == "sub-02"
    result = client.post(api + "/snapshots", data={"label": "v1"})
    assert result.status_code == 201
    assert client.get(api + "/snapshots").json()[0]["label"] == "v1"
    assert len(client.get(api + "/snapshots/1").json()["files"]) == result.json()["files"]


def test_legacy_upgrade(tmp_path, app):
    from lazybids_ui.src.migrate import upgrade
    from sqlalchemy import create_engine, text

    engine = create_engine(f"sqlite:///{tmp_path}/legacy.db")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE dataset (id INTEGER PRIMARY KEY, folder TEXT)"))
        conn.execute(text("INSERT INTO dataset VALUES (9, 'study')"))
    upgrade(engine)
    upgrade(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT folder,project_id,storage FROM dataset")).one() == (
            "study",
            1,
            "linked",
        )


def test_storage_and_snapshot_drift(shared, tmp_path):
    api = "/api/v1/datasets/1"
    client = shared("owner")
    result = client.post(
        "/html/datasets/create", data={"name": "other", "folder": str(tmp_path / "study")}
    )
    assert result.status_code == 403
    client.post(api + "/snapshots", data={"label": "source"})
    url = api + "/snapshots/1/verify"
    assert client.get(url).json()["matches"]
    (tmp_path / "flat" / "note.txt").write_text("revised")
    assert not client.get(url).json()["matches"]
    (tmp_path / "flat" / "other").symlink_to(tmp_path / "study")
    assert client.get("/api/dataset/1").status_code == 403


def test_retry_download(client, monkeypatch):
    from unittest.mock import Mock

    from lazybids_ui.src import models

    download = Mock(side_effect=[OSError(), None])
    monkeypatch.setattr(models.openneuro, "download", download)
    client.post("/html/datasets/create", data={"name": "D", "DatabaseID": "ds123456"})
    assert client.post("/admin/datasets/3/retry").status_code == 200
    assert client.post("/admin/datasets/3/retry").status_code == 409
    assert download.call_count == 2


def test_group_namespace(app, shared):
    from lazybids_ui.src import identity

    client = shared("owner")
    form = {"project_id": 1, "subject": "team", "role": "researcher", "group": "true"}
    assert client.post("/admin/members", data=form).status_code == 200
    assert shared("team").get("/api/dataset/1").status_code == 404
    app.dependency_overrides[identity.identify] = lambda: identity.Identity(
        "example", "new", groups=("team",)
    )
    assert client.get("/api/dataset/1").status_code == 200


def test_browser_session(monkeypatch, app):
    import time
    from unittest.mock import AsyncMock, Mock

    from fastapi import Depends, FastAPI
    from lazybids_ui.src import identity

    config = dict(
        MODE="oidc",
        ISSUER="https://id.example",
        ORIGIN="https://data.example",
        AUDIENCE="api",
        CLIENT_ID="web",
        CLIENT_SECRET="test",
        SESSION_SECRET="x" * 40,
    )
    for k, v in config.items():
        monkeypatch.setenv("LAZYBIDS_" + k, v)
    provider = Mock()
    provider.authorize_access_token = AsyncMock(
        return_value={
            "userinfo": {
                "sub": "s",
                "iss": config["ISSUER"],
                "exp": time.time() + 300,
                "groups": ["lab"],
            }
        }
    )
    monkeypatch.setattr(identity.OAuth, "register", lambda *a, **kw: provider)
    server = FastAPI()
    identity.configure(server)

    @server.get("/")
    def me(user=Depends(identity.identify)):
        return user

    with TestClient(server, base_url=config["ORIGIN"]) as browser:
        assert browser.get("/").status_code == 401
        result = browser.get("/callback")
        assert result.json()["groups"] == ["lab"]
        assert browser.get("/", headers={"Authorization": "Basic invalid"}).status_code == 401
        browser.post("/logout")
        assert browser.get("/").status_code == 401


def test_offline_recovery(app, client, monkeypatch):
    import sys

    from lazybids_ui import maintenance
    from lazybids_ui.src import access, models

    with Session(models.engine) as db:
        item = db.get(models.Dataset, 1)
        item.OpenNeuroID = "ds000001"
        item.storage = "managed"
        item.state = models.JobStatus.RUNNING
        db.add(item)
        db.commit()
    monkeypatch.setattr(sys, "argv", ["maintenance", "recover-jobs"])
    maintenance.main()
    monkeypatch.setenv("LAZYBIDS_ISSUER", "https://id.example")
    monkeypatch.setattr(sys, "argv", ["maintenance", "bootstrap-owner", "1", "lead"])
    maintenance.main()
    with pytest.raises(SystemExit):
        maintenance.main()
    with Session(models.engine) as db:
        assert db.get(models.Dataset, 1).state == models.JobStatus.FAILURE
        assert db.get(access.Membership, (1, "https://id.example", "lead")).role == "owner"


def test_catalogue_edit(shared, tmp_path):
    path = tmp_path / "flat/dataset_description.json"
    original = path.read_bytes()
    url = "/html/dataset/1/edit"
    data = {"name": "Updated", "description": "Example"}
    assert shared("researcher").post(url, data=data).status_code == 404
    assert "Remove from catalogue" not in shared("curator").get(url).text
    assert shared("curator").post(url, data=data).status_code == 200
    assert "Updated" in shared("owner").get(url).text
    assert path.read_bytes() == original


def test_access_token_contract(monkeypatch, app):
    import time
    from unittest.mock import Mock

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from fastapi import HTTPException
    from lazybids_ui.src import identity

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    keys = Mock()
    keys.get_signing_key_from_jwt.return_value.key = key.public_key()
    monkeypatch.setattr(identity, "signing_keys", lambda issuer: keys)
    claims = {
        "sub": "worker",
        "groups": ["lab"],
        "iss": "https://id.example",
        "aud": "api",
        "exp": int(time.time()) + 600,
        "iat": int(time.time()),
    }

    def verify(**changes):
        token = jwt.encode({**claims, **changes}, key, algorithm="RS256")
        return identity.bearer_identity(token, claims["iss"], "api")

    assert verify() == ("worker", ("lab",))
    for changes in ({"aud": "web"}, {"iss": "https://other.invalid"}, {"exp": 0}):
        with pytest.raises(HTTPException) as result:
            verify(**changes)
        assert result.value.status_code == 401


def test_preservation_requires_owner(shared):
    form = {"label": "v1", "preserve": "on"}
    url = "/api/v1/datasets/1/snapshots"
    assert shared("curator").post(url, data=form).status_code == 404
    assert shared("owner").post(url, data=form).status_code == 201
    assert shared("other").get("/api/dataset/3").status_code == 404


def test_read_old_voxels_over_http(server, client, tmp_path):
    import numpy as np
    import SimpleITK as sitk

    from lazybids import connect

    api = "/api/v1/datasets/1/snapshots"
    result = client.post(api, data={"label": "baseline", "preserve": "on"})
    assert result.status_code == 201
    copy = result.json()["preserved_id"]
    assert client.delete("/api/dataset/1").status_code == 409
    image = tmp_path / "flat/sub-01/anat/sub-01_T1w.nii.gz"
    sitk.WriteImage(sitk.GetImageFromArray(np.zeros((3, 4, 5), dtype=np.int16)), str(image))
    remote = connect(server)
    assert remote.get_dataset(ds_id=1).subjects["sub-01"].scans["sub-01_T1w"].numpy.max() == 0
    before = remote.get_dataset(ds_name="flat", version="baseline")
    assert before.subjects["sub-01"].scans["sub-01_T1w"].numpy.max() == 59
    check = remote.verify_snapshot(1, result.json()["id"])
    assert not check["matches"] and check["preserved_matches"]
    assert client.delete(f"/api/dataset/{copy}").status_code == 409
    assert client.delete(api + "/1").status_code == 200
    with pytest.raises(ValueError, match="No preserved"):
        remote.get_dataset(ds_id=1, version="baseline")


def test_workspace_one_upgrade(app, tmp_path):
    from lazybids_ui.src.migrate import upgrade
    from sqlalchemy import create_engine, text

    engine = create_engine(f"sqlite:///{tmp_path}/upgrade.sqlite")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
        conn.execute(text("INSERT INTO alembic_version VALUES ('workspace_1')"))
        conn.execute(text("CREATE TABLE snapshot (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO snapshot VALUES (1)"))
    upgrade(engine)
    upgrade(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT id,preserved_id FROM snapshot")).one() == (1, None)


def test_preservation_rejects_drift(shared, monkeypatch, tmp_path):
    from lazybids_ui.src import workspace

    original = workspace.manifest

    def changed(folder):
        result = original(folder)
        if "managed" in str(folder):
            result["files"] = []
        return result

    monkeypatch.setattr(workspace, "manifest", changed)
    client = shared("owner")
    url = "/api/v1/datasets/1/snapshots"
    assert client.post(url, data={"label": "v1", "preserve": "on"}).status_code == 409
    assert client.get(url).json() == []
    assert list((tmp_path / "managed").iterdir()) == []


def test_branch_prune_and_reassign(shared, tmp_path):
    from pathlib import Path
    from lazybids_ui.src import models

    api = "/api/v1/datasets/1/snapshots"
    client = shared("owner")
    source = tmp_path / "flat/notes.txt"
    source.write_text("before")

    def capture(label, **options):
        result = client.post(api, data={"label": label, "preserve": "on", **options})
        assert result.status_code == 201
        return result.json()

    first = capture("first")
    source.write_text("after")
    middle = capture("middle")
    last = capture("last")
    branch = capture("alternative", parent_id=first["id"])
    assert last["parent_id"] == middle["id"]
    assert branch["parent_id"] == first["id"]
    with Session(models.engine) as db:

        def folder(version):
            return Path(db.get(models.Dataset, version["preserved_id"]).folder)

        old, removed, kept = map(folder, [first, middle, last])
    assert (old / "notes.txt").read_text() == "before"
    assert (kept / "notes.txt").samefile(removed / "notes.txt")
    assert not (kept / "notes.txt").samefile(source)
    assert (old / "dataset_description.json").samefile(kept / "dataset_description.json")
    url = f"/api/v1/datasets/{last['preserved_id']}/storage"
    assert client.get(url).json()["size"]["effective_bytes"] == 0
    assert "Version tree" in client.get("/admin").text
    assert shared("curator").delete(api + "/2").status_code == 404
    assert shared("owner").delete(api + "/2").status_code == 200
    assert not removed.exists()
    assert client.get(api + "/2").status_code == 404
    assert client.delete(api + "/2").status_code == 404
    assert client.get(api + "/3/verify").json()["preserved_matches"]
    assert client.get(url).json()["size"]["effective_bytes"] == len("after")
    assert client.post(api, data={"label": "bad", "parent_id": 2}).status_code == 422
    assert client.delete(api + "/1").status_code == 200
    assert client.get(api + "/4/verify").json()["preserved_matches"]
    assert source.read_text() == "after"
    assert "#2 · Removed" in client.get("/admin").text


def test_project_storage_budget(shared, tmp_path):
    budget = "/admin/projects/1/budget"
    usage = "/api/v1/projects/1/storage"
    api = "/api/v1/datasets/1/snapshots"
    form = {"label": "v", "preserve": "true"}
    assert shared("owner").post(budget, data={"budget_bytes": 0}).status_code == 403
    assert shared("researcher").get(usage).status_code == 404
    admin = shared("admin")
    assert admin.post(budget, data={"budget_bytes": -1}).status_code == 422
    assert admin.post(budget, data={"budget_bytes": 0}).status_code == 200
    assert "datasets" not in admin.get(usage).json()
    owner = shared("owner")
    assert owner.get(usage).json()["used_bytes"] == 0
    assert owner.post(api, data=form).status_code == 507
    assert owner.get(api).json() == []
    assert owner.post(api, data={"label": "inventory"}).status_code == 201
    assert (
        owner.post(
            "/html/datasets/create", data={"name": "download", "DatabaseID": "ds123456"}
        ).status_code
        == 409
    )
    assert shared("admin").post(budget, data={"budget_bytes": 2**40}).status_code == 200
    assert shared("owner").post(api, data=form).status_code == 201
    used = owner.get(usage).json()["used_bytes"]
    assert 0 < used < 2**40
    shared("admin").post(budget, data={"budget_bytes": used})
    assert shared("owner").post(api, data=form).status_code == 201
    (tmp_path / "flat/new.txt").write_text("extra")
    assert owner.post(api, data=form).status_code == 507
    assert owner.get(usage).json()["remaining_bytes"] == 0
    assert shared("admin").post(budget, data={"budget_bytes": ""}).status_code == 200
    assert shared("owner").get(usage).json()["budget_bytes"] is None


def test_budget_blocks_managed_imports(client, tmp_path, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile

    target = tmp_path / "storage"
    monkeypatch.setenv("LAZYBIDS_DATA_PATH", str(target))
    client.post("/admin/projects/1/budget", data={"budget_bytes": 1})
    create = "/html/datasets/create"
    data = {"name": "study", "CopyFolder": "on", "folder": str(tmp_path / "flat")}
    assert client.post(create, data=data).status_code == 507
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr("dataset_description.json", "{}")
    assert (
        client.post(
            create, data={"name": "zip"}, files={"zipfile": ("a.zip", buf.getvalue())}
        ).status_code
        == 507
    )
    assert not target.exists() or not list(target.iterdir())


def test_remove_refuses_unexpected_files(shared, tmp_path):
    api = "/api/v1/datasets/1/snapshots"
    client = shared("owner")
    client.post(api, data={"label": "capture", "preserve": True})
    folder = next((tmp_path / "managed").iterdir())
    (folder / "unexpected").write_text("keep")
    assert client.delete(api + "/1").status_code == 409
    assert (folder / "unexpected").is_file()
    assert (
        client.post("/admin/datasets/1/snapshots/1/remove", data={"confirm": 2}).status_code == 422
    )


def test_detaching_managed_import_keeps_budget_charge(client, tmp_path, monkeypatch):
    monkeypatch.setenv("LAZYBIDS_DATA_PATH", str(tmp_path / "managed"))
    data = {"name": "study", "CopyFolder": "on", "folder": str(tmp_path / "flat")}
    assert client.post("/html/datasets/create", data=data).status_code == 200
    url = "/api/v1/projects/1/storage"
    used = client.get(url).json()["used_bytes"]
    assert used > 0
    assert client.delete("/api/dataset/3").status_code == 200
    report = client.get(url).json()
    assert report["used_bytes"] == report["detached_bytes"] == used


def test_repeated_names_count_once(tmp_path, app):
    from lazybids_ui.src.storage import measure

    (tmp_path / "a").write_bytes(b"abc")
    (tmp_path / "b").hardlink_to(tmp_path / "a")
    assert measure(tmp_path, set()) == {"effective_bytes": 3, "exclusive_bytes": 3, "full_bytes": 6}


def test_workspace_two_keeps_existing_versions_and_large_budgets(app, tmp_path):
    from lazybids_ui.src.migrate import upgrade
    from sqlalchemy import create_engine, text

    engine = create_engine(f"sqlite:///{tmp_path}/upgrade.sqlite")
    with engine.begin() as conn:
        for sql in [
            "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)",
            "INSERT INTO alembic_version VALUES ('workspace_2')",
            "CREATE TABLE snapshot (id INTEGER PRIMARY KEY, preserved_id INTEGER)",
            "INSERT INTO snapshot VALUES (1,9)",
            "CREATE TABLE project (id INTEGER PRIMARY KEY)",
            "INSERT INTO project VALUES (1)",
        ]:
            conn.execute(text(sql))
    upgrade(engine)
    upgrade(engine)
    with engine.begin() as conn:
        assert conn.execute(text("SELECT preserved_id,parent_id,removed FROM snapshot")).one() == (
            9,
            None,
            False,
        )
        assert conn.execute(text("SELECT budget_bytes FROM project")).scalar() is None
        conn.execute(text("UPDATE project SET budget_bytes=1099511627776"))
        assert conn.execute(text("SELECT budget_bytes FROM project")).scalar() == 2**40


def test_failed_hardlink_does_not_publish_partial_version(shared, tmp_path, monkeypatch):
    import os

    api = "/api/v1/datasets/1/snapshots"
    client = shared("owner")
    form = {"label": "capture", "preserve": True}
    assert client.post(api, data=form).status_code == 201

    def unavailable(*args):
        raise OSError("no hard links")

    monkeypatch.setattr(os, "link", unavailable)
    assert client.post(api, data=form).status_code == 409
    assert len(client.get(api).json()) == 1
    assert len(list((tmp_path / "managed").iterdir())) == 1
    assert client.get(api + "/1/verify").json()["preserved_matches"]


def test_htmx_versions_roles(shared):
    url = "/html/dataset/1/versions"
    assert shared("viewer").get(url).status_code == 404
    assert shared("admin").get(url).status_code == 404
    curator = shared("curator")
    assert "Capture" in curator.get(url).text
    assert "Preserve files" not in curator.get(url).text
    result = curator.post(
        "/api/v1/datasets/1/snapshots",
        data={"label": "<alpha>", "dashboard": "true"},
        headers={"HX-Request": "true"},
    )
    assert result.status_code == 204 and result.headers["HX-Trigger"] == "versionsChanged"
    reader = shared("researcher")
    panel = reader.get(url).text
    assert "&lt;alpha&gt;" in panel
    assert "Capture" not in panel and "Remove version" not in panel
    assert "Managed storage" not in panel
    assert "Working dataset · Matches" in reader.get(url + "/1?check=true").text
    assert reader.get("/html/dataset/2/versions/1").status_code == 404
    owner = shared("owner").get(url).text
    assert "Remove version" in owner and "Managed storage" in owner
    assert "Edit budget" not in owner


def test_portable_checksum_manifest(shared, tmp_path):
    import hashlib
    import shutil
    import subprocess
    from lazybids_ui.src.versions import checksum_file

    root = tmp_path / "flat"
    for name in ("two words", "unicodé", "back\\slash", "new\nline"):
        (root / name).write_text(name)
    api = "/api/v1/datasets/1/snapshots"
    client = shared("owner")
    for label in ("first", "second"):
        assert client.post(api, data={"label": label}).status_code == 201
    url = api + "/1/manifest.sha256"
    result = client.get(url)
    assert result.status_code == 200
    digest = hashlib.sha256(result.content).hexdigest()
    addressed = f"/api/v1/datasets/1/manifests/{digest}"
    assert client.get(addressed).content == result.content
    assert client.get(api).json()[0]["manifest_sha256"] == digest
    assert client.get(addressed.replace("/1/", "/2/")).status_code == 404
    assert digest in result.headers["content-disposition"]
    assert digest in client.get("/html/dataset/1/versions/1").text
    assert result.content == client.get(api + "/2/manifest.sha256").content
    assert result.content == checksum_file(
        {"files": list(reversed(client.get(api + "/1").json()["files"]))}
    )
    assert str(tmp_path).encode() not in result.content
    if shutil.which("sha256sum"):
        subprocess.run(
            ["sha256sum", "--check", "--strict", "-"], input=result.content, cwd=root, check=True
        )
    assert shared("viewer").get(url).status_code == 404
    assert shared("owner").delete(api + "/1").status_code == 200
    assert client.get(url).status_code == 404
    assert client.get(addressed).content == result.content
    assert client.delete(api + "/2").status_code == 200
    assert client.get(addressed).status_code == 404


def test_overview_requires_researcher(shared):
    url = "/api/v1/datasets/1/overview?subject=sub-01"
    assert shared("viewer").get(url).status_code == 404
    assert shared("admin").get(url).status_code == 404
    assert shared("researcher").get(url).status_code == 200
    assert shared("researcher").get(url.replace("/1/", "/2/")).status_code == 404
    assert (
        shared("viewer").get("/api/v1/datasets/1/overlay?subject=sub-01&scan=x&layer=y").status_code
        == 404
    )
