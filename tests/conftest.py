import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lazybids"))
from examples.synthetic import generate


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    # Configure the catalogue before importing the application.
    root = tmp_path_factory.mktemp("catalogue")
    os.environ["LAZYBIDS_DATABASE_URL"] = f"sqlite:///{root}/test.db"
    os.environ["LAZYBIDS_DATA_PATH"] = str(root)
    from lazybids_ui.main import app

    return app


@pytest.fixture
def client(app, tmp_path, monkeypatch):
    from lazybids_ui.src import models

    models.get_ds.cache_clear()
    engine = models.create_engine(f"sqlite:///{tmp_path}/db.sqlite")
    monkeypatch.setattr(models, "engine", engine)
    models.migrate.upgrade(engine)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000)) as client:
        for name in ("flat", "study"):
            folder = generate(tmp_path / name, name == "study")
            response = client.post(
                "/html/datasets/create", data={"name": name, "folder": str(folder)}
            )
            assert response.status_code == 200
        yield client


@pytest.fixture
def server(app, client):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(500):
                if server.started:
                    break
                time.sleep(0.01)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)
