"""Small temporal previews. Never hand a complete recording to a dataframe."""

import csv
import gzip
import math
from pathlib import Path

import numpy as np

SECONDS = 30
BINS = 480
LIMIT = 2 * 1024**2


def number(value):
    value = float(value)
    if not math.isfinite(value) or abs(value) > 1e12:
        raise ValueError("Invalid metadata")
    return value


def envelope(samples, rate, start, label, unit):
    # Preserve short spikes even when the screen has fewer pixels than samples.
    samples = np.asarray(samples, dtype=float)
    if not len(samples) or not np.isfinite(samples).all():
        raise ValueError("No finite signal")
    edges = np.linspace(0, len(samples), min(BINS, len(samples)) + 1, dtype=int)[:-1]
    lo = np.minimum.reduceat(samples, edges)
    hi = np.maximum.reduceat(samples, edges)
    return {
        "label": str(label)[:40],
        "unit": str(unit)[:18],
        "rate": rate,
        "start": start,
        "end": start + len(samples) / rate,
        "low": lo.tolist(),
        "high": hi.tolist(),
    }


def rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raw = raw[:LIMIT].rpartition(b"\n")[0]
    return csv.reader(raw.decode("utf-8-sig").splitlines(), delimiter="\t")


def events(path):
    reader = rows(path)
    fields = next(reader, [])
    onset = fields.index("onset")
    duration = fields.index("duration")
    kind = fields.index("trial_type") if "trial_type" in fields else None
    result = []
    for row in reader:
        if not row or row[onset] == "n/a":
            continue
        t = number(row[onset])
        length = 0 if row[duration] == "n/a" else number(row[duration])
        if t < SECONDS and t + length >= 0 and length >= 0:
            result.append(
                {
                    "start": t,
                    "duration": length,
                    "label": row[kind][:48] if kind is not None else "event",
                }
            )
        if len(result) == 128:
            break
    return result


def physiology(path, fields):
    rate = number(fields["SamplingFrequency"])
    start = number(fields["StartTime"])
    columns = fields["Columns"]
    if not 0.001 <= rate <= 1e6 or not isinstance(columns, list) or not columns:
        raise ValueError("Invalid physiology metadata")
    values = [[] for _ in columns[:4]]
    for i, row in enumerate(rows(path)):
        if start + i / rate >= SECONDS or i >= 100000:
            break
        for j, channel in enumerate(values):
            channel.append(number(row[j]))
    return [
        envelope(channel, rate, start, name, fields.get(name, {}).get("Units", ""))
        for name, channel in zip(columns, values, strict=False)
    ]


def edf_annotations(stream, blocks, stride, records, start):
    """Read EDF+ time-stamped annotation lists within a bounded prefix."""
    result = []
    remaining = 128 * 1024
    origin = None
    for record in range(min(records, 120)):
        for position, width in blocks:
            if width > remaining or len(result) >= 128:
                return result
            stream.seek(position + record * stride)
            remaining -= width
            for tal in stream.read(width).split(b"\x00"):
                if not tal:
                    continue
                stamp, *texts = tal.split(b"\x14")
                onset, sep, duration = stamp.partition(b"\x15")
                time = number(onset)
                if origin is None:
                    # The first timekeeping entry may include fractional seconds.
                    origin = time
                time = start + (time - origin)
                length = number(duration) if sep else 0
                if length < 0 or time >= SECONDS or time + length < 0:
                    continue
                for text in texts:
                    if text:
                        result.append(
                            {"start": time, "duration": length, "label": text.decode("utf8")[:48]}
                        )
                        if len(result) == 128:
                            return result
    return result


def edf(path: Path, offset: int, start: float, limit=4):
    """Continuous 16-bit EDF or EDF+C. Sample at most four channels from 120 records."""
    with path.open("rb", buffering=0) as stream:
        header = stream.read(256)
        if len(header) != 256 or header[:8].strip() != b"0" or b"EDF+D" in header[192:236]:
            raise ValueError("Expected continuous EDF")
        count = int(header[252:])
        duration = number(header[244:252])
        size = int(header[184:192])
        if not 1 <= count <= 2048 or size != 256 * (1 + count) or not 0.001 <= duration <= 86400:
            raise ValueError("Bad EDF header")
        data = stream.read(count * 256)
        if len(data) != count * 256:
            raise ValueError("Short EDF header")

        def field(index, position, width=8):
            begin = count * position + index * width
            return data[begin : begin + width].decode("ascii").strip()

        lengths = [int(field(i, 216)) for i in range(count)]
        if min(lengths) < 1 or max(lengths) > 1_000_000:
            raise ValueError("Bad sample count")
        stride = 2 * sum(lengths)
        available = (path.stat().st_size - size) // stride
        records = int(header[236:244])
        if records == -1:
            records = available
        if not 1 <= records <= available:
            raise ValueError("Truncated recording")
        channels = [i for i in range(count) if field(i, 0, 16) != "EDF Annotations"]
        annotations = []
        if header[192:197] == b"EDF+C":
            blocks = []
            position = size
            for i, length in enumerate(lengths):
                if field(i, 0, 16) == "EDF Annotations":
                    blocks.append((position, 2 * length))
                position += 2 * length
            annotations = edf_annotations(
                stream, blocks, stride, min(records, math.ceil(SECONDS / duration)), start
            )
        result = []
        for i in channels[offset : offset + limit]:
            n = lengths[i]
            pmin, pmax = number(field(i, 104)), number(field(i, 112))
            dmin, dmax = number(field(i, 120)), number(field(i, 128))
            if dmax <= dmin or pmax == pmin:
                raise ValueError("Invalid calibration")
            first = size + 2 * sum(lengths[:i])
            chunks = []
            remaining = min(125000, math.ceil(SECONDS * n / duration))
            for record in range(min(records, 120)):
                stream.seek(first + record * stride)
                take = min(remaining, n)
                samples = np.frombuffer(stream.read(2 * take), dtype="<i2")
                if len(samples) != take:
                    raise ValueError("Short record")
                chunks.append(samples)
                remaining -= take
                if remaining <= 0:
                    break
            scaled = (np.concatenate(chunks).astype(float) - dmin) * (pmax - pmin) / (
                dmax - dmin
            ) + pmin
            trace = envelope(scaled, n / duration, start, field(i, 0, 16), field(i, 96))
            # Sparse samples across the whole recording, including the last record.
            spread = []
            for record in np.linspace(0, records - 1, min(records, 16), dtype=int):
                stream.seek(first + int(record) * stride)
                section = np.frombuffer(stream.read(2 * min(n, 128)), dtype="<i2")
                span = (int(section.max()) - int(section.min())) * abs(
                    (pmax - pmin) / (dmax - dmin)
                )
                spread.append(span)
            trace["spread"] = spread
            result.append(trace)
        return result, len(channels), duration * records, annotations
