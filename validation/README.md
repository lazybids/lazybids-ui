# Open-data viewer checks

These optional checks compare one browser configuration and selected slices with independent readers. They require a disposable local catalogue and public downloads. Keep all recordings and generated images outside the checkout. The fixture groups unrelated sources as separate subjects. It does not represent a simultaneous acquisition or a complete BIDS study.

## Reproduce

From the UI repository root with its normal environment and built assets, start an isolated local instance. Keep the temporary path for the second terminal.

```sh
work=$(mktemp -d)
echo "$work"
LAZYBIDS_DATABASE_URL="sqlite:///$work/db.sqlite" LAZYBIDS_DATA_PATH="$work/managed" \
  .venv/bin/python -m uvicorn lazybids_ui.main:app --host 127.0.0.1 --port 8094
```

In a second terminal at the repository root, set `work` to that printed path. Check the source terms before downloading.

```sh
set -e
checks="$PWD/validation"
cd "$work"
python3 -m venv env
. env/bin/activate
pip install mne==1.13.2 nilearn==0.14.1 nibabel==5.5.0 matplotlib requests pillow playwright
playwright install chromium
curl -fLO https://physionet.org/files/eegmmidb/1.0.0/S001/S001R03.edf
curl -fL https://physionet.org/files/bidmc/1.0.0/bidmc_csv/bidmc_01_Signals.csv -o signals.csv
base=https://s3.amazonaws.com/openneuro.org/ds000001
run="$base/sub-01/func/sub-01_task-balloonanalogrisktask_run-01"
curl -fL "${run}_bold.nii.gz" -o bold.nii.gz
curl -fL "${run}_events.tsv" -o events.tsv
curl -fL "$base/task-balloonanalogrisktask_bold.json" -o bold.json
sha256sum -c "$checks/SHA256SUMS"
python "$checks/setup_study.py"
curl -fsS -o /dev/null -d name=Reference --data-urlencode "folder=$PWD/reference" http://127.0.0.1:8094/html/datasets/create
python "$checks/references.py"
python "$checks/browser.py"
python "$checks/pixels.py"
```

The scripts assume dataset 1. Optionally set `REACT_URL` to a local React preview proxying this instance before running browser.py. Inspect the PNG pairs under results. Stop both servers afterwards.

## Observations

| Source and captures | Comparison | Observed |
| --- | --- | --- |
| [Schalk, EEGMMIDB](https://physionet.org/content/eegmmidb/1.0.0/) EEG / MNE | 30 s at 160 Hz, 64 channels × 480 min/max pairs against MNE. Raw.plot shows the first four channels on a common scale. | Max error 1.14e-13 µV. All eight [EDF+ annotations](https://www.edfplus.info/specs/edfplus.html) matched within 1 µs including labels. |
| [Pimentel et al., BIDMC](https://physionet.org/content/bidmc/1.0.0/) Physio / raw | 3,750 samples each from RESP, PLETH and II compared with CSV columns and Matplotlib | Max error 0 for extrema |
| [OpenNeuro ds000001](https://openneuro.org/datasets/ds000001) Full / Clip / epi | 300 frames, TR 2 s, eight events in 30 s. Only the first 15 frames opened in NiiVue. | All five time selections matched, including 1.999 and 2 s. Grayscale correlation with RAS-oriented source around 0.995 vs 0.931 mirrored. |
| [Nilearn MNI152](https://nilearn.github.io/stable/modules/generated/nilearn.datasets.load_mni152_template.html) MNI-0 / roi | Binary gray matter mask restricted to negative world x, z = 22 mm | Dice 1.000 at 11,369 visible voxel centers, including 1,701 positives |

The pixel checks assume a centered axial slice, axis-aligned inputs, default zoom, the current palette and a 1× device pixel ratio. Colored crosshairs are excluded. Compare orientation and features visually as well. Correlation is insensitive to linear contrast changes. The EEG envelope loses sample order within bins. This does not establish accuracy for oblique acquisitions, multiclass overlays, clock drift, EMG, clinical interpretation or whole-recording quality.
