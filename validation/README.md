# Viewer release checks

Run before each viewer release. Use sibling checkouts named `lazybids`, `lazybids-ui` and `lazybids-react`. Install the normal UI environment in `.venv` and run `npm ci` in both clients. Use Linux with Bash, Node, Python 3.12, uv, curl, sha256sum and Chromium runtime dependencies. Leave loopback ports 8094 and 5175 free.

Read the linked data terms before running. The check downloads the inputs in [sources.txt](sources.txt), verifies all 16 [checksums](SHA256SUMS), builds an isolated catalogue and runs both clients in Chromium. A download failure, missing client or failed comparison stops the check. The temporary directory and servers are cleaned up on exit. The independent recordings have separate time origins. This fixture is not a simultaneous acquisition.

```sh
# From lazybids-ui, save pairs outside Git for visual review.
EVIDENCE_DIR="$HOME/viewer-$(git rev-parse --short HEAD)" bash validation/release.sh
# Install in each release checkout only if there is no existing pre-push hook.
for repo in . ../lazybids-react; do
    test -e "$repo/.git/hooks/pre-push" || install -m755 validation/pre-push "$repo/.git/hooks/pre-push"
done
```

The local hook checks version tag pushes matching `*.*.*` on a clean tracked checkout of the tagged commit. React also runs the suite before `npm version`. Hooks are local to the checkout. Tags created on GitHub bypass them. For public UI-only builds use `HTMX_ONLY=1` to omit the private React client. Keep the release review on both clients.

Inspect the matching PNGs below for orientation, clipping, peak timing, labels and unexpected changes in contrast. Record the tested commits, measurements and review in the PR. Hold the release on any unexplained discrepancy. Do not commit the data or captures.

## Reference observations

| Inputs | Checks | Observed |
| --- | --- | --- |
| [EEGMMIDB](https://physionet.org/content/eegmmidb/1.0.0/) EEG, Motor, Rest / MNE | S001R03, S002R04 and S109R01. First 30 s at 160 Hz, 64 channels each. MNE plots the first four channels using a common scale. | 92,160 min/max pairs. Max error 1.14e-13 µV. 17 EDF+ labels and timestamps matched within 1 µs. |
| [Examples of Electromyograms](https://physionet.org/content/emgdb/1.0.0/) MuscleA, MuscleB / WFDB | 12 and 27 whole seconds from emg_healthy and emg_myopathy at 4 kHz converted to EDF without padding | 960 pairs vs original WFDB, max error 7.22e-16 mV |
| [MIT-BIH](https://physionet.org/content/mitdb/1.0.0/) Heart / WFDB | Record 100, leads MLII and V5, 360 Hz for 30 s, converted to TSV | 960 pairs, exact |
| [BIDMC](https://physionet.org/content/bidmc/1.0.0/) Physio / raw | RESP, PLETH, II from recording 01 at 125 Hz for 30 s | 1,440 pairs, exact |
| [ds000001](https://openneuro.org/datasets/ds000001) Full, Clip / epi and [ds000005](https://openneuro.org/datasets/ds000005) Game, GameClip / epi | 300 and 240 volumes, TR 2 s. 8 and 6 events in 30 s. Image checks on the first 15 frames of each run. | Five seeks per run including 1.999 and 2 s. Grayscale correlation with RAS-oriented source 0.9949 and 0.9977 vs 0.931 and 0.936 mirrored. |
| [Nilearn MNI152](https://nilearn.github.io/stable/modules/generated/nilearn.datasets.load_mni152_template.html) MNI-0 / roi | Binary gray matter mask restricted to negative world x, z = 22 mm | Dice 1.000 at 11,369 visible voxel centers, including 1,701 positives |

The pixel check assumes axis-aligned inputs, a centered axial slice, default zoom, the current palette and a 1× device pixel ratio. Colored crosshairs are excluded. For even slice counts, the center is interpolated halfway between two planes. Correlation is insensitive to linear contrast changes. SVG parity on 11 timelines checks client consistency. The independent readers check the underlying values. Signal envelopes lose sample order within bins. These checks do not establish accuracy for oblique acquisitions, multiclass overlays, clock drift, clinical interpretation or whole-recording quality.
