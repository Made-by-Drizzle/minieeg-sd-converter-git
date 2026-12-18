#!/usr/bin/env python3
"""Convert MiniEEG V3 SD-card ZIP files to CSV and EDF.

Usage: python convert_sd_zip.py recording.zip -o output_dir
"""
from __future__ import annotations
import argparse, csv, json, math, struct, zipfile
from datetime import datetime, timezone
from pathlib import Path

FRAME_SIZE, HEADER_SIZE = 144, 32
SAMPLES_PER_FRAME, CHANNELS, RATE = 14, 4, 500
SCALE_UV = 900000.0 / (32768 * 360)

def segment_index(name: str) -> int:
    if not (name.startswith("seg_") and name.endswith(".bin")):
        raise ValueError(f"invalid segment name: {name}")
    stem = name[4:-4]
    if len(stem) != 6 or not stem.isdigit():
        raise ValueError(f"invalid segment name: {name}")
    return int(stem)

def utc_text(ms: int) -> str:
    if not ms: return "Unknown"
    return datetime.fromtimestamp(ms / 1000, timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

def load_zip(path: Path, allow_gaps=False, allow_incomplete=False):
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        if names.count("task_meta.json") != 1:
            raise ValueError("ZIP must contain exactly one task_meta.json")
        segs = [n for n in names if n.startswith("seg_") and n.endswith(".bin")]
        segs.sort(key=segment_index)
        if [segment_index(n) for n in segs] != list(range(len(segs))):
            raise ValueError("segment indexes must be continuous from 000000")
        meta = json.loads(zf.read("task_meta.json").decode("utf-8-sig"))
        frames, seqs, overrange, segment_report = [], [], [], []
        for name in segs:
            raw = zf.read(name)
            if len(raw) % FRAME_SIZE:
                if not allow_incomplete:
                    raise ValueError(f"{name}: size {len(raw)} is not a multiple of {FRAME_SIZE}")
                raw = raw[:len(raw) - len(raw) % FRAME_SIZE]
            count = len(raw) // FRAME_SIZE
            vals = []
            for i in range(count):
                off = i * FRAME_SIZE
                h = raw[off:off + HEADER_SIZE]
                if h[0] != 0x53 or h[1] != CHANNELS or h[2] != SAMPLES_PER_FRAME:
                    raise ValueError(f"{name} frame {i}: invalid marker/channel/sample count")
                if h[16] != 0 or any(h[17:32]) or h[3] & 0xFE:
                    raise ValueError(f"{name} frame {i}: reserved/flags fields invalid")
                if int.from_bytes(h[8:16], "little") != 0:
                    raise ValueError(f"{name} frame {i}: non-zero timestamp")
                seq = int.from_bytes(h[4:8], "big")
                seqs.append(seq)
                if h[3] & 1: overrange.append(len(seqs) - 1)
                payload = raw[off + HEADER_SIZE:off + FRAME_SIZE]
                vals.extend(struct.unpack("<" + "h" * (SAMPLES_PER_FRAME * CHANNELS), payload))
            frames.extend(vals)
            segment_report.append({"name": name, "bytes": len(raw), "frames": count,
                                   "first_seq": seqs[-count] if count else None,
                                   "last_seq": seqs[-1] if count else None})
        gaps = []
        for i, (a, b) in enumerate(zip(seqs, seqs[1:])):
            jump = (b - a) & 0xffffffff
            if jump != 1: gaps.append({"after_frame": i, "from_seq": a, "to_seq": b, "missing_frames": (jump - 1) & 0xffffffff})
        if gaps and not allow_gaps:
            raise ValueError(f"sequence gaps found ({len(gaps)}); use --allow-gaps to continue")
        samples = [frames[i:i + CHANNELS] for i in range(0, len(frames), CHANNELS)]
        return meta, samples, {"segments": segment_report, "gaps": gaps, "overrange_samples": overrange,
                               "frame_count": len(seqs), "sample_count": len(samples)}

def write_general_csv(path, samples):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["time_ms", "CH1_uV", "CH2_uV", "CH3_uV", "CH4_uV"])
        for i, row in enumerate(samples): w.writerow([i * 2] + [f"{x * SCALE_UV:.6f}" for x in row])

def write_app_csv(path, meta, samples, device_name):
    with path.open("w", newline="", encoding="utf-8") as f:
        f.write("# EEG Data Recording\n# DeviceName=" + device_name + "\n# SampleRate=500\n# ChannelCount=4\n# ActiveChannels=4\n")
        f.write("# StartTime=" + utc_text(int(meta.get("actual_start_ms", 0))) + "\n\n")
        f.write("timestamp_ms,ch1_raw,ch2_raw,ch3_raw,ch4_raw\n")
        for i, row in enumerate(samples): f.write(f"{i*2},{row[0]},{row[1]},{row[2]},{row[3]}\n")
        f.write("# EndTime=" + utc_text(int(meta.get("actual_start_ms", 0)) + len(samples) * 2) + "\n")
        f.write(f"# Duration={len(samples)*2}ms\n")

def _field(value, size): return str(value).ljust(size)[:size]
def write_edf(path, meta, samples):
    records = math.ceil(len(samples) / SAMPLES_PER_FRAME)
    padded = samples + [[0, 0, 0, 0]] * (records * SAMPLES_PER_FRAME - len(samples))
    start = datetime.fromtimestamp(int(meta.get("actual_start_ms", 0)) / 1000, timezone.utc) if meta.get("actual_start_ms") else datetime.now(timezone.utc)
    # EDF fixed header, 256 bytes plus 256 bytes per signal.
    h = [_field("0", 8), _field("X", 80), _field("MiniEEG", 80), _field(start.strftime("%d.%m.%y"), 8), _field(start.strftime("%H.%M.%S"), 8), _field(256 + 256 * CHANNELS, 8), _field("", 44), _field(records, 8), _field("0.028", 8), _field(CHANNELS, 4)]
    labels = [f"EEG CH{i}" for i in range(1, 5)]
    for x in labels: h.append(_field(x, 16))
    for _ in labels: h.append(_field("", 80))
    for _ in labels: h.append(_field("uV", 8))
    for _ in labels: h.append(_field(-2500.0, 8))
    for _ in labels: h.append(_field(2499.962, 8))
    for _ in labels: h.append(_field(-32768, 8))
    for _ in labels: h.append(_field(32767, 8))
    for _ in labels: h.append(_field("", 80))
    for _ in labels: h.append(_field(SAMPLES_PER_FRAME, 8))
    for _ in labels: h.append(_field("", 32))
    with path.open("wb") as f:
        f.write("".join(h).encode("ascii"))
        for r in range(records):
            for c in range(CHANNELS):
                for row in padded[r*SAMPLES_PER_FRAME:(r+1)*SAMPLES_PER_FRAME]: f.write(struct.pack("<h", max(-32768, min(32767, int(row[c])))))

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("zip", type=Path); p.add_argument("-o", "--output", type=Path)
    p.add_argument("--device-name", default="Unknown"); p.add_argument("--allow-gaps", action="store_true")
    p.add_argument("--allow-incomplete", action="store_true")
    a = p.parse_args(); out = a.output or a.zip.with_suffix(""); out.mkdir(parents=True, exist_ok=True)
    meta, samples, report = load_zip(a.zip, a.allow_gaps, a.allow_incomplete)
    stem = f"task_{int(meta.get('task_id', 0)):06d}"
    write_general_csv(out / (stem + "_uv.csv"), samples); write_app_csv(out / (stem + "_raw.csv"), meta, samples, a.device_name); write_edf(out / (stem + ".edf"), meta, samples)
    report.update({"metadata": meta, "sample_rate_hz": RATE, "scale_uv_per_code": SCALE_UV, "strict": not (a.allow_gaps or a.allow_incomplete)})
    (out / (stem + "_report.json")).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"converted {a.zip} -> {out} ({len(samples)} samples)")
if __name__ == "__main__": main()
