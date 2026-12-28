"""Build separate reference subjects. None of the recordings are simultaneous."""

import json
import shutil
from pathlib import Path

import edfio
import nibabel as nib
import numpy as np
import wfdb
from cases import EEG, EMG, GAME
from nilearn import datasets

root = Path("reference")
root.mkdir(exist_ok=True)
(root / "dataset_description.json").write_text('{"Name":"Reference checks","BIDSVersion":"1.11.0"}')


def folder(sub, kind):
    path = root / ("sub-" + sub) / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


p = folder("Physio", "func") / "sub-Physio_task-monitor_physio"
data = np.loadtxt("signals.csv", delimiter=",", skiprows=1)
assert np.allclose(data[:3750, 0], np.arange(3750) / 125)
np.savetxt(str(p) + ".tsv.gz", data[:, [1, 2, 5]], delimiter="\t", fmt="%.10g")
p.with_suffix(".json").write_text(
    json.dumps({"Columns": ["RESP", "PLETH", "II"], "SamplingFrequency": 125, "StartTime": 0})
)
mni = datasets.load_mni152_template(resolution=2)
gm = datasets.load_mni152_gm_mask(resolution=2)
np.testing.assert_equal(gm.affine, mni.affine)
labels = np.asarray(gm.dataobj, dtype=np.uint8).copy()
labels[
    nib.affines.apply_affine(mni.affine, np.indices(labels.shape).reshape(3, -1).T)[:, 0].reshape(
        labels.shape
    )
    >= 0
] = 0
nib.save(mni, folder("MNI", "anat") / "sub-MNI_T1w.nii.gz")
out = root / "derivatives/test/sub-MNI/anat"
out.mkdir(exist_ok=True, parents=True)
nib.save(nib.Nifti1Image(labels, mni.affine), out / "sub-MNI_desc-left_mask.nii.gz")

for sub, filename in EEG.items():
    shutil.copyfile(filename, folder(sub, "eeg") / f"sub-{sub}_task-recording_eeg.edf")

for sub, filename in EMG.items():
    raw = wfdb.rdrecord(filename)
    # Keep whole seconds without padding. One ADC count is 0.0001 mV.
    n = len(raw.p_signal) // raw.fs * raw.fs
    signal = edfio.EdfSignal(
        raw.p_signal[:n, 0],
        raw.fs,
        label="EMG",
        physical_dimension="mV",
        physical_range=(-3.2768, 3.2767),
    )
    edfio.Edf([signal]).write(folder(sub, "emg") / f"sub-{sub}_task-recording_emg.edf")

ecg = wfdb.rdrecord("100", sampto=10800)
assert ecg.fs == 360
p = folder("Heart", "func") / "sub-Heart_task-monitor_physio"
np.savetxt(str(p) + ".tsv.gz", ecg.p_signal, delimiter="\t", fmt="%.10g")
fields = {"Columns": ecg.sig_name, "SamplingFrequency": ecg.fs, "StartTime": 0}
for name, unit in zip(ecg.sig_name, ecg.units, strict=True):
    fields[name] = {"Units": unit}
p.with_suffix(".json").write_text(json.dumps(fields))


def add_run(subject, clip, task, source, sidecar):
    for suffix in ("bold.json", "events.tsv", "bold.nii.gz"):
        src = sidecar if suffix == "bold.json" else source + suffix
        name = f"_task-{task}_run-01_{suffix}"
        shutil.copyfile(src, folder(subject, "func") / f"sub-{subject}{name}")
        dest = folder(clip, "func") / f"sub-{clip}{name}"
        if suffix == "bold.nii.gz":
            original = nib.load(src)
            nib.save(original.slicer[:, :, :, :15], dest)
            np.testing.assert_array_equal(
                original.dataobj[:, :, :, :15], np.asanyarray(nib.load(dest).dataobj)
            )
        else:
            shutil.copyfile(src, dest)


add_run("Full", "Clip", "balloonanalogrisktask", "", "bold.json")
add_run("Game", "GameClip", "mixedgamblestask", GAME + "_", "task-mixedgamblestask_bold.json")
