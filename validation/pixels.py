import json
from pathlib import Path

import nibabel as nib
import numpy as np
from cases import GAME
from PIL import Image


def plane(image, name):
    img = nib.as_closest_canonical(image)
    nx, ny, nz = img.shape
    info = json.loads(Path(f"results/{name}.json").read_text())
    np.testing.assert_allclose(
        info["mm"][:3],
        nib.affines.apply_affine(img.affine, (np.array(img.shape) - 1) / 2),
        atol=0.001,
    )
    assert info["left"][0] < 0.5 < info["right"][0]
    pixels = np.array(Image.open(f"results/{name}.png").convert("RGB"), float)
    h, w, _ = pixels.shape
    dx, dy, _ = img.header.get_zooms()
    zoom = min(h / (ny * dy), w / (nx * dx))
    x = np.floor(w / 2 + (np.arange(nx) - (nx - 1) / 2) * zoom * dx).astype(int)
    y = np.floor(h / 2 - (np.arange(ny) - (ny - 1) / 2) * zoom * dy).astype(int)
    rgb = pixels[y[:, None], x[None, :]]
    # The centered crosshair lies halfway between planes for even slice counts.
    data = np.asarray(img.dataobj)
    return rgb, data[:, :, (nz - 1) // 2 : nz // 2 + 1].mean(axis=2).T


mask = nib.load("reference/derivatives/test/sub-MNI/anat/sub-MNI_desc-left_mask.nii.gz")
rgb, ref = plane(mask, "MNI-0")
valid = rgb[:, :, 0] <= rgb[:, :, 1] + 20
pred = rgb[:, :, 1] > rgb[:, :, 0] + 20
dice = 2 * (pred * ref * valid).sum() / ((pred * valid).sum() + (ref * valid).sum())
print("mask", dice, valid.sum(), (pred * valid).sum(), (ref * valid).sum())
assert dice > 0.99 and valid.sum() > 11000
for sub, source in [("Clip", "bold.nii.gz"), ("GameClip", GAME + "_bold.nii.gz")]:
    orig = nib.load(source)
    for t, i in [(0, 0), (1.999, 0), (2, 1), (16.754, 8), (29.99, 14)]:
        rgb, ref = plane(orig.slicer[:, :, :, i], f"{sub}-{t}")
        valid = rgb.max(axis=2) - rgb.min(axis=2) < 10

        observed = rgb[:, :, 0][valid]
        direct = np.corrcoef(observed, ref[valid])[0, 1]
        mirrored = np.corrcoef(observed, ref[:, ::-1][valid])[0, 1]
        print(sub, t, direct, mirrored, valid.sum())
        assert valid.sum() > 3900 and direct > 0.99 and direct > mirrored
