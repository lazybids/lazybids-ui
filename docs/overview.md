# Session overview

Select a participant and session or open a participant without sessions. Both HTMX and the React explorer show a compact time plot when the session contains previewable data. Select a recording, click a trace or drag **Time**. Each row has its own vertical scale. Compare the numeric peak-to-peak values and units, not the height of two different rows.

## R1 · Time

[![Events, physiology and fMRI](media/r1.jpg)](media/r1.mp4)

The first 30 seconds give a quick view of events, physiology and regularly sampled BOLD volumes. An earlier physiological start can extend the axis below zero. Orange intervals are events. Purple bars represent frame timing only. They are not measurements of brain activity. Selecting an event updates the active trial label.

Use a same-stem JSON sidecar. Physiology and stimulation recordings need Columns, StartTime and SamplingFrequency. BOLD needs RepetitionTime. The preview does not resolve inherited metadata or irregular VolumeTiming. It reads a maximum of 2 MiB of decompressed TSV data per file, up to 100,000 rows and four columns for physiology and up to 128 events per table. Incomplete or unsupported data can shorten the preview or produce a warning. A missing preview does not imply a missing recording.

## R2 · Signals

[![EEG and EMG channel pages](media/r2.jpg)](media/r2.mp4)

The server reads continuous 16-bit EDF or EDF+C directly. It calibrates physical units. A separate EDF+ row shows embedded annotations independently of BIDS events. Counts refer to displayed entries. The reader samples at most 120 records, 128 KiB and 128 labels per EDF+C file. The first timekeeping timestamp defines sample zero. Labels are shortened to 48 characters and may contain free text. De-identify recordings before sharing. Select **Next channels** for the next four channels. Up to 480 minimum/maximum pairs per channel preserve brief peaks within the sampled window. Each EDF trace uses at most 120 records or 125,000 samples.

Expand **Across the recording** for the peak-to-peak range of up to 128 samples at the start of each of up to 16 evenly spaced records, including the last. The bars have independent row scales. They do not measure the gaps. A flat preview cannot rule out an artefact elsewhere. Discontinuous EDF+D, BDF, BrainVision and EEGLAB are outside this reader.

## R3 · Together

[![Linked timeline and NiiVue segmentation](media/r3.jpg)](media/r3.mp4)

The overview groups matching task, run, acquisition, direction and echo entities. EDF starts on an independent clock unless the operator supplies **LazyBIDSStartTime** in the matching sidecar. This optional LazyBIDS extension gives the time in seconds of EDF sample zero relative to the run origin. Use zero only for a documented simultaneous start. Do not infer this value from file names. There is no clock drift correction.

In HTMX, choose **Open** on a small 4D NIfTI. The timeline moves the BOLD frame and changing the frame moves the shared cursor within the preview window. The React proof of concept shows the temporal summary without embedding NiiVue. Neither client downloads EDF or NIfTI payloads automatically for the overview.

Opening a volume explicitly transfers the complete file. To limit browser memory use, the inline NIfTI preview estimates eight bytes per component per voxel across all frames and offers metadata only above 128 MiB. This is a conservative viewer guard, not a dataset size limit. Original file downloads remain separate. The overview checks up to 12 timed files per session. Indexing and storage access checks can still scale with dataset file count.

### Segmentation overlays

For a 3D scan, place an integer `_dseg.nii[.gz]` or `_mask.nii[.gz]` in the matching subject, session and modality folder under `derivatives/<pipeline>/`. Choose **Segmentation** and adjust **Opacity**. Choose **Off** to remove the overlay. Nearest-neighbour interpolation preserves labels. Zero is transparent. The five display colours repeat, so colour alone is not a label identifier.

The server checks spatial dimensions, spacing, origin and direction. Incompatible grids are omitted. No resampling or automatic registration is performed. Confirm the correct source anatomy yourself. The viewer accepts up to 1,024 distinct nonnegative labels in the range 0–65,535. Probabilistic maps are unsupported.

## Try it locally

Use matching feature branches of lazybids and lazybids-ui. From a fresh directory, run the [synthetic generator](https://github.com/lazybids/lazybids/blob/feature/revival-tests/examples/multimodal.py) with Python, SimpleITK and NumPy. Register its `pulse` folder, open sub-01 and ses-A, and try the T1w overlay and the task-focus BOLD volume. The fixture illustrates viewer behavior and is not a clinical or BIDS validation reference.

Researchers can call `GET /api/v1/datasets/1/overview?subject=sub-01&session=ses-A&offset=0`. Offset counts EDF channels. Each run has events, tracks with low and high envelopes and BOLD timing. File paths and EDF patient fields are excluded. The overlay endpoint resolves a selected relative derivative against the compatible layers for the authorized scan.

Further reading includes [BIDS physiology](https://bids-specification.readthedocs.io/en/stable/modality-specific-files/physiological-recordings.html), [BIDS imaging derivatives](https://bids-specification.readthedocs.io/en/stable/derivatives/imaging.html) and the [EDF file specification](https://www.edfplus.info/specs/edf.html).

See the [open-data checks](https://github.com/lazybids/lazybids-ui/tree/feature/revival-tests/validation) for the comparison with MNE-Python, NiBabel and Nilearn.
