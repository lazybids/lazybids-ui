"""Generate independent views from the original files and check API values."""

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import mne
import nibabel as nib
import numpy as np
import requests
import wfdb
from cases import EEG, EMG, GAME
from matplotlib.colors import ListedColormap
from nilearn import plotting

out = Path("results")
out.mkdir(exist_ok=True)


def get(sub, offset=0):
    data = requests.get(
        "http://127.0.0.1:8094/api/v1/datasets/1/overview",
        params={"subject": "sub-" + sub, "offset": offset},
        timeout=30,
    )
    data.raise_for_status()
    assert not data.json()["warnings"], sub
    (run,) = data.json()["runs"]
    return run


def check(trace, signal):
    bins = min(480, len(signal))
    slices = [signal[i * len(signal) // bins : (i + 1) * len(signal) // bins] for i in range(bins)]
    expected = [[min(s), max(s)] for s in slices]
    actual = np.array([trace["low"], trace["high"]]).T
    return np.max(np.abs(actual - expected))


mne.set_log_level("ERROR")
for sub, filename in EEG.items():
    raw = mne.io.read_raw_edf(filename, preload=False)
    sr = raw.info["sfreq"]
    values = raw.get_data(start=0, stop=int(sr * 30), units="uV")
    errors = []
    for offset in range(0, 64, 4):
        run = get(sub, offset)
        assert (
            run["channels"] == 64 and len(run["tracks"]) == 4 and run["seconds"] == raw.n_times / sr
        )
        for i, trace in enumerate(run["tracks"], offset):
            assert trace["label"] == "EEG " + raw.ch_names[i]
            assert trace["rate"] == sr and trace["unit"] == "uV"
            errors.append(check(trace, values[i]))
    annotations = run["annotations"]
    assert [a["label"] for a in annotations] == list(
        raw.annotations.description[raw.annotations.onset < 30]
    )
    for key, values in [("start", raw.annotations.onset), ("duration", raw.annotations.duration)]:
        np.testing.assert_allclose(
            [a[key] for a in annotations], values[: len(annotations)], atol=1e-6, rtol=0
        )
    assert max(errors) < 1e-8
    print(sub, "EEG max error in microvolt", max(errors), "annotations", len(annotations))
    mne.viz.set_browser_backend("matplotlib")
    fig = raw.plot(
        duration=30,
        n_channels=4,
        scalings={"eeg": 180e-6},
        remove_dc=False,
        show=False,
        show_scrollbars=False,
        show_scalebars=True,
        decim=1,
        show_options=False,
    )
    fig.set_size_inches(12, 4)
    fig.savefig(out / f"MNE-{sub}.png", dpi=100)
    plt.close(fig)

data = np.loadtxt("signals.csv", skiprows=1, delimiter=",")[:3750]
fig, axes = plt.subplots(3, 1, figsize=(12, 3.8), sharex=True)
errors_phys = []
for trace, column, ax in zip(get("Physio")["tracks"], [1, 2, 5], axes, strict=True):
    errors_phys.append(check(trace, data[:, column]))
    ax.plot(data[:, 0], data[:, column], lw=0.85)
    ax.set_ylabel(trace["label"])
    ax.set_xlim(0, 30)
fig.tight_layout()
fig.savefig(out / "raw.png")
print("physio max", max(errors_phys), flush=True)
assert max(errors_phys) < 1e-8

for sub, filename in {**EMG, "Heart": "100"}.items():
    raw = wfdb.rdrecord(filename)
    n = min(30, len(raw.p_signal) // raw.fs) * raw.fs
    tracks = get(sub)["tracks"]
    assert len(tracks) == raw.n_sig
    fig, axes = plt.subplots(len(tracks), 1, figsize=(12, 3), squeeze=False)
    for i, trace in enumerate(tracks):
        assert trace["rate"] == raw.fs and trace["unit"].lower() == raw.units[i].lower()
        assert (
            trace["end"] == n / raw.fs
            and trace["start"] == 0
            and trace["label"].endswith(raw.sig_name[i])
        )
        signal = raw.p_signal[:n, i]
        error = check(trace, signal)
        print(sub, trace["label"], "samples", n, "max error mV", error)
        assert error < 1e-8
        ax = axes[i, 0]
        ax.plot(np.arange(n) / raw.fs, signal, lw=0.6)
        ax.set_xlim(0, n / raw.fs)
        ax.set_ylabel(raw.sig_name[i] + " (mV)")
    fig.tight_layout()
    fig.savefig(out / f"WFDB-{sub}.png")
    plt.close(fig)

for sub, source, events_file, frames in [
    ("Full", "bold.nii.gz", "events.tsv", 300),
    ("Game", GAME + "_bold.nii.gz", GAME + "_events.tsv", 240),
]:
    full = get(sub)
    orig = nib.load(source)
    assert orig.shape[3] == full["bold"][0]["frames"] == frames
    assert orig.header.get_zooms()[3] == full["bold"][0]["tr"] == 2
    with open(events_file) as events:
        expected = [
            (float(e["onset"]), float(e["duration"]), e.get("trial_type", "event"))
            for e in csv.DictReader(events, delimiter="\t")
            if float(e["onset"]) < 30
        ]
    actual = [(e["start"], e["duration"], e["label"]) for e in full["events"]]
    print(sub, "events", len(actual), actual == expected, flush=True)
    assert expected == actual
    for t, frame in [(0, 0), (2, 1), (16.754, 8), (29.99, 14)]:
        vol = orig.slicer[:, :, :, frame]
        if vol.shape[2] % 2 == 0:
            # Resample halfway along z so Nilearn plots the same physical plane.
            from nilearn.image import resample_img

            target = vol.affine.copy()
            target[:3, 3] += vol.affine[:3, 2] / 2
            vol = resample_img(
                vol, target_affine=target, target_shape=vol.shape, interpolation="linear"
            )
        z = nib.affines.apply_affine(vol.affine, [32, 32, (orig.shape[2] - 1) // 2])[2]
        plotting.plot_epi(
            vol,
            display_mode="z",
            cut_coords=[z],
            draw_cross=False,
            annotate=True,
            cmap="gray",
            output_file=out / f"epi-{sub}-{t}.png",
            resampling_interpolation="nearest",
        )
t1 = nib.load("reference/sub-MNI/anat/sub-MNI_T1w.nii.gz")
mask = nib.load("reference/derivatives/test/sub-MNI/anat/sub-MNI_desc-left_mask.nii.gz")
plotting.plot_roi(
    mask,
    bg_img=t1,
    display_mode="z",
    cut_coords=[22],
    draw_cross=False,
    alpha=0.8,
    cmap=ListedColormap(["#49e2c2"]),
    black_bg=True,
    output_file=out / "roi.png",
)
