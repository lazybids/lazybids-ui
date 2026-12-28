"""Build separate reference subjects. None of the recordings are simultaneous."""

import json
import shutil
from pathlib import Path

import nibabel as nib
import numpy as np
from nilearn import datasets

root = Path("reference")
root.mkdir(exist_ok=True)
(root / "dataset_description.json").write_text('{"Name":"Reference checks","BIDSVersion":"1.11.0"}')


def folder(sub, kind):
    path = root / ("sub-" + sub) / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


shutil.copyfile("S001R03.edf", folder("EEG", "eeg") / "sub-EEG_task-motor_eeg.edf")
p = folder("Physio", "func") / "sub-Physio_task-monitor_physio"
data = np.loadtxt("signals.csv", delimiter=",", skiprows=1)
assert np.allclose(data[:3750, 0], np.arange(3750) / 125)
np.savetxt(str(p) + ".tsv.gz", data[:, [1, 2, 5]], delimiter="\t", fmt="%.10g")
p.with_suffix(".json").write_text(
    json.dumps({"Columns": ["RESP", "PLETH", "II"], "SamplingFrequency": 125, "StartTime": 0})
)
for sub in ["Full", "Clip"]:
    f = folder(sub, "func")
    for suffix in ["bold.json", "events.tsv", "bold.nii.gz"]:
        dest = f / f"sub-{sub}_task-balloonanalogrisktask_run-01_{suffix}"
        if sub == "Clip" and suffix.endswith(".gz"):
            original = nib.load("bold.nii.gz")
            nib.save(original.slicer[:, :, :, :15], dest)
            np.testing.assert_array_equal(
                original.dataobj[:, :, :, :15], np.asanyarray(nib.load(dest).dataobj)
            )
        else:
            shutil.copyfile(suffix, dest)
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
