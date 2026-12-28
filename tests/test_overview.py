"""Portable fixture, bounded reads, session boundaries and real WebGL overlay."""

import subprocess

import pytest
import numpy as np
from examples.multimodal import generate


@pytest.fixture
def pulse(client, tmp_path):
    root = generate(tmp_path / "pulse")
    response = client.post("/html/datasets/create", data={"name": "Pulse", "folder": str(root)})
    assert response.status_code == 200
    return root


URL = "/api/v1/datasets/3/overview?subject=sub-01&session=ses-A"
OVERLAY = "/api/v1/datasets/3/overlay"
LAYER = "derivatives/demo/sub-01/ses-A/anat/sub-01_ses-A_desc-focus_dseg.nii.gz"
PARAMS = dict(subject="sub-01", session="ses-A", scan="sub-01_ses-A_T1w", layer=LAYER)


def test_overview(client, pulse):
    response = client.get(URL)
    assert response.status_code == 200
    assert len(response.content) < 150_000
    assert str(pulse).encode() not in response.content
    report = response.json()
    assert not report["warnings"]
    (run,) = report["runs"]
    assert run["channels"] == 8 and len(run["events"]) == 10
    assert run["bold"][0]["frames"] == 30
    assert run["bold"][0]["tr"] == 1
    assert run["tracks"][0]["label"] == "EEG Fp1"
    assert run["tracks"][-1]["start"] == -1
    assert all(len(t["low"]) <= 480 for t in run["tracks"])
    page = client.get(URL + "&offset=4").json()["runs"][0]
    assert [t["label"] for t in page["tracks"]][:4] == ["EEG O1", "EEG O2", "EMG Left", "EMG Right"]
    assert client.get(URL + "&offset=-1").status_code == 422
    assert client.get(URL.replace("ses-A", "ses-B")).status_code == 404
    assert client.get(URL.replace("sub-01", "../")).status_code == 404


def test_independent_clock_and_bad_inputs(client, pulse):
    folder = pulse / "sub-01/ses-A"
    next((folder / "eeg").glob("*.json")).write_text("{}")
    next((folder / "emg").glob("*.edf")).write_bytes(b"short")
    next((folder / "func").glob("*physio.tsv.gz")).write_bytes(b"invalid")
    data = client.get(URL).json()
    assert len(data["warnings"]) == 2
    assert len(data["runs"]) == 2
    independent = next(r for r in data["runs"] if "independent" in r["name"])
    assert not independent["bold"] and len(independent["tracks"]) == 4


def test_peak_preservation(app):
    from lazybids_ui.src.signals import envelope

    values = np.zeros(120000)
    values[453:455] = [27, -81]
    trace = envelope(values, 4000, 0, "lead", "uV")
    assert len(trace["high"]) == 480
    assert max(trace["high"]) == 27 and min(trace["low"]) == -81


def test_sparse_56_gib_edf(app, tmp_path, monkeypatch):
    from pathlib import Path
    from examples.multimodal import edf
    from lazybids_ui.src import signals

    path = tmp_path / "large.edf"
    edf(path, "eeg", seconds=1)
    records = 56 * 2**30 // (6 * 256 * 2)
    with path.open("r+b") as stream:
        stream.seek(236)
        stream.write(str(records).ljust(8).encode())
        stream.truncate(7 * 256 + records * 6 * 256 * 2)
    original = Path.open
    reads = []

    def track(self, *args, **kwargs):
        handle = original(self, *args, **kwargs)
        read = handle.read

        def bounded(n=-1):
            assert 0 <= n <= 250000
            reads.append(n)
            return read(n)

        handle.read = bounded
        return handle

    monkeypatch.setattr(Path, "open", track)
    traces, count, seconds = signals.edf(path, 0, 0)
    assert seconds == records and count == 6
    assert sum(reads) < 80000
    assert len(traces[0]["spread"]) == 16 and traces[0]["spread"][-1] == 0


def test_overlay_rejects_misalignment_and_arbitrary_paths(client, pulse):
    import SimpleITK as sitk

    layer = pulse / LAYER
    assert client.get(OVERLAY, params=PARAMS).content == layer.read_bytes()
    for path in ["../dataset_description.json", str(layer), LAYER.replace("sub-01", "sub-02")]:
        assert client.get(OVERLAY, params={**PARAMS, "layer": path}).status_code == 404
    other = layer.with_name(layer.name.replace("desc-focus", "run-02"))
    other.write_bytes(layer.read_bytes())
    assert (
        client.get(
            OVERLAY, params={**PARAMS, "layer": other.relative_to(pulse).as_posix()}
        ).status_code
        == 404
    )
    image = sitk.ReadImage(str(layer))
    image.SetOrigin((1, 2, 3))
    sitk.WriteImage(image, str(layer))
    assert client.get(OVERLAY, params=PARAMS).status_code == 404


@pytest.mark.browser
def test_overlay_in_chromium(server, pulse):
    subprocess.run(["node", "tests/overview.mjs", server], check=True, timeout=45)
