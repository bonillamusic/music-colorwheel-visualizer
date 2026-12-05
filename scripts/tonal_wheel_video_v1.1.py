#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import subprocess
import os
import time
from pathlib import Path
from collections import defaultdict
from PIL import Image

from render_color_piano_roll_v2_5 import (
    parse_musicxml,
    merge_tied_notes,
    quarters_to_seconds_factory,
    build_palette_lookup,
)

from conic_gradient import (
    render_conic_gradient,
)

from concurrent.futures import (ProcessPoolExecutor, as_completed)

# ------------------------------------------------------------
# CONFIG
# ------------------------------------------------------------

FRAME_WIDTH = 256
FRAME_HEIGHT = 144
FPS = 60
WHEEL_ROTATION = 270  # degrees
MAX_FADE_TIME = 0.15 # seconds
FADE_FRACTION = 0.25

# canonical PC names for debugging only
PC_NAMES = {
    0: "C",
    1: "Db",
    2: "D",
    3: "Eb",
    4: "E",
    5: "F",
    6: "F#",
    7: "G",
    8: "Ab",
    9: "A",
    10: "Bb",
    11: "B",
}

# ------------------------------------------------------------
# OKLCH helpers
# ------------------------------------------------------------

def parse_oklch(s):
    inside = s[s.find("(")+1:-1]
    l, c, h = inside.split()
    return float(l), float(c), float(h)

print()
print("=" * 60)
print("TONAL WHEEL VIDEO GENERATOR")
print("=" * 60)
print()

# ------------------------------------------------------------
# wheel geometry
# ------------------------------------------------------------

def load_wheels(path):

    rows = json.loads(Path(path).read_text())

    wheels = {}

    for row in rows:

        fifths = int(row["fifths"])

        wheel = {}

        for pc in range(12):
            wheel[pc] = float(row[str(pc)])

        wheels[fifths] = wheel

    return wheels

# ------------------------------------------------------------
# palette helpers
# ------------------------------------------------------------

def build_hue_lookup(palette):

    hue_by_pc = {}

    for midi, row in palette.items():

        pc = midi % 12

        if pc not in hue_by_pc:
            hue_by_pc[pc] = row["_H"]

    return hue_by_pc

# ------------------------------------------------------------
# key lookup
# ------------------------------------------------------------

def fifths_at_time(qpos, key_events):

    current = 0

    for q, fifths in key_events:

        if q <= qpos:
            current = fifths
        else:
            break

    return current

# ------------------------------------------------------------
# slices
# ------------------------------------------------------------

def build_slices(notes, key_events):

    boundaries = set()

    for n in notes:

        boundaries.add(n.start_q)
        boundaries.add(n.start_q + n.dur_q)

    boundaries = sorted(boundaries)

    slices = []

    for i in range(len(boundaries) - 1):

        t0 = boundaries[i]
        t1 = boundaries[i + 1]

        if t1 <= t0:
            continue

        active = []

        for n in notes:

            ns = n.start_q
            ne = n.start_q + n.dur_q

            if ns <= t0 < ne:
                active.append(n)

        slices.append({
            "start_q": t0,
            "end_q": t1,
            "active": active,
            "fifths": fifths_at_time(t0, key_events),
        })

    return slices

# ------------------------------------------------------------
# gradient stop generation
# ------------------------------------------------------------

def build_stops(
    slice_data,
    wheel,
    palette,
    hue_by_pc,
):
    active_notes = slice_data["active"]
    fifths = slice_data["fifths"]

    geom = wheel[fifths]

    stops = []

    active_pcs = set()

    for n in active_notes:

        midi = n.midi
        pc = midi % 12

        active_pcs.add(pc)

        row = palette.get(midi)

        if row is None:

            candidates = [
                p
                for p in palette
                if p % 12 == pc
            ]

            midi2 = min(
                candidates,
                key=lambda p: abs(p - midi)
            )

            row = palette[midi2]

        pos = geom[pc]

        stops.append(
            (
                pos,
                (
                    row["_L"],
                    row["_C"],
                    row["_H"],
                )
            )
        )

    # inactive pitch-class placeholders

    for pc in range(12):

        if pc in active_pcs:
            continue

        pos = geom[pc]
        hue = hue_by_pc[pc]

        stops.append(
            (
                pos,
                (
                    0.0,
                    0.0,
                    hue,
                )
            )
        )

    stops.sort(key=lambda x: x[0])

    # force closure

    first_color = stops[0][1]

    stops.append(
        (
            42,
            first_color,
        )
    )

    angle_stops = []

    for pos, color in stops:

        angle = pos * (360.0 / 42.0)

        angle_stops.append(
            (
                angle,
                color,
            )
        )

    return angle_stops

# ------------------------------------------------------------
# frame rendering
# ------------------------------------------------------------

def render_frame(
    stops,
    out_png,
    width,
    height,
):

    image = render_conic_gradient(
        width,
        height,
        WHEEL_ROTATION,
        stops,
    )

    image.save(out_png)

# ------------------------------------------------------------
# crossfade helper
# ------------------------------------------------------------

def generate_crossfade_frames(
    image_a,
    image_b,
    output_dir,
    frame_index,
    transition_frames,
):
    img_a = Image.open(image_a).convert("RGB")
    img_b = Image.open(image_b).convert("RGB")

    generated = []

    for i in range(1, transition_frames + 1):
        alpha = i / (transition_frames + 1)
        blended = Image.blend(img_a, img_b, alpha)
        out_path = output_dir / (f"frame_{frame_index:06d}.png")
        blended.save(out_path)
        generated.append(out_path)
        frame_index += 1

    return generated, frame_index

def render_slice_worker(args):
    (
        index,
        slice_data,
        wheels,
        palette,
        hue_by_pc,
        frame_dir,
        width,
        height
    ) = args

    stops = build_stops(
        slice_data,
        wheels,
        palette,
        hue_by_pc,
    )

    png = Path(frame_dir) / (f"frame_{index:06d}.png")

    render_frame(
        stops,
        png,
        width,
        height,
    )

    return str(png)

# ------------------------------------------------------------
# video
# ------------------------------------------------------------

def build_video(
    metadata,
    output_video,
    frame_dir,
):

    timeline = Path(frame_dir) / "timeline.txt"

    lines = []

    for row in metadata:

        lines.append(
            f"file '{Path(row['frame']).name}'"
        )

        lines.append(
            f"duration {row['duration']:.6f}"
        )

    last = metadata[-1]

    lines.append(
        f"file '{Path(last['frame']).name}'"
    )

    lines.append(
        f"duration {last['duration']:.6f}"
    )

    lines.append(
        f"file '{Path(last['frame']).name}'"
    )

    timeline.write_text(
        "\n".join(lines)
    )

    timeline_duration = 0.0
    for line in lines:
        if line.startswith("duration"):
            timeline_duration += float(line.split()[1])

    subprocess.run([
        "ffmpeg",
        "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(timeline),
        "-fps_mode", "vfr",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        output_video,
    ], check=True)

# ------------------------------------------------------------
# main
# ------------------------------------------------------------

def main():

    ap = argparse.ArgumentParser()

    ap.add_argument(
        "musicxml",
        type=Path,
    )

    ap.add_argument(
        "palette",
        type=Path,
    )

    ap.add_argument(
        "wheel",
        type=Path,
    )

    ap.add_argument(
        "--frames",
        default="frames",
    )

    ap.add_argument(
        "--video",
        default="tonal-wheel.mkv",
    )

    ap.add_argument(
        "--width",
        type=int,
        default=426,
    )

    ap.add_argument(
        "--height",
        type=int,
        default=240,
    )

    args = ap.parse_args()

    palette = build_palette_lookup(
        args.palette
    )

    hue_by_pc = build_hue_lookup(
        palette
    )

    wheels = load_wheels(
        args.wheel
    )

    notes_raw, _, tempo_map, _, _, key_events = \
        parse_musicxml(args.musicxml)

    notes = merge_tied_notes(notes_raw)
    print(f"Loaded {len(notes)} notes from {args.musicxml}")
    print(f"Found {len(key_events)} key events from {args.musicxml}")

    slices = build_slices(
        notes,
        key_events,
    )
    print(f"Generated {len(slices)} harmonic slices")

    last_note_end = max(n.start_q + n.dur_q for n in notes)
    print(f"Last note end_qL: {last_note_end}")

    q2s = quarters_to_seconds_factory(
        tempo_map
    )

    frame_dir = Path(args.frames)
    frame_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    for png in frame_dir.glob("frame_*.png"):
        png.unlink()

    metadata = []

    print()
    print("Rendering frames...")
    print()

    work_items = [
        (
            i,
            s,
            wheels,
            palette,
            hue_by_pc,
            str(frame_dir),
            args.width,
            args.height,
        )
        for i, s in enumerate(slices)
    ]

    for i, s in enumerate(slices):
        start_sec = q2s(s["start_q"])
        end_sec = q2s(s["end_q"])
        metadata.append({
            "frame": str(frame_dir / f"frame_{i:06d}.png"),
            "duration": end_sec - start_sec,
            "start": start_sec,
            "end": end_sec,
            "fifths": s["fifths"],
        })

    workers = max(1, os.cpu_count() // 2)

    render_start = time.perf_counter()

    with ProcessPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(render_slice_worker, item)
            for item in work_items
        ]

        completed = 0

        for future in as_completed(futures):
            future.result()
            completed += 1
            if (completed == 1 or completed % 25 == 0 or completed == len(futures)):
                print(f"Rendered {completed} of {len(futures)} frames")

    print(
        f"\nRendering took "
        f"{time.perf_counter() - render_start:.1f} seconds"
    )
    rendered_frames = sorted(frame_dir.glob("frame_*.png"))

    enhanced_metadata = []

    new_frame_index = len(rendered_frames)

    print()
    print("Generating crossfade frames...")
    print()

    total_pairs = len(metadata) - 1

    for i in range(len(metadata)):
        if(i < total_pairs and (i == 0 or i % 10 == 0 or i == total_pairs - 1)):
            print(f"Generating crossfade frames for slice {i + 1} of {total_pairs}")

    for i in range(len(metadata)):

        row = metadata[i]

        # Determine transition duration dynamically
        if i < len(metadata) - 1:

            next_row = metadata[i + 1]

            transition_time = min(
                MAX_FADE_TIME,
                min(
                    row["duration"],
                    next_row["duration"]
                ) * FADE_FRACTION
            )

            transition_frames = max(1, round(FPS * transition_time))

        else:

            transition_time = 0.0

        # Reduce static display duration by fade duration
        base_duration = max(
            0.0,
            row["duration"] - transition_time
        )

        enhanced_metadata.append({
            **row,
            "duration": base_duration
        })

        if i == len(metadata) - 1:
            continue

        transitions, new_frame_index = generate_crossfade_frames(
            rendered_frames[i],
            rendered_frames[i + 1],
            frame_dir,
            new_frame_index,
            transition_frames,
        )

        fade_duration = (
            transition_time /
            transition_frames
        )

        for tframe in transitions:

            enhanced_metadata.append({
                "frame": str(tframe),
                "duration": fade_duration,
                "start": row["end"],
                "end": row["end"],
                "fifths": row["fifths"],
            })
    
    print()
    print("Writing metadata...")
    print()
    
    Path(frame_dir / "metadata.json").write_text(
        json.dumps(enhanced_metadata, indent=2)
    )

    print()
    print("Building MKV...")
    print()

    original_duration = sum(row["duration"] for row in metadata)
    enhanced_duration = sum(row["duration"] for row in enhanced_metadata)

    print()
    print(f"Original duration: {original_duration:.3f} seconds")
    print(f"Enhanced duration: {enhanced_duration:.3f} seconds")
    print(f"Difference: {enhanced_duration - original_duration:.3f} seconds")
    print()

    print(f"Last metadata end: "
          f"{metadata[-1]['end']:.3f}")

    print(
    "Minimum duration:",
    min(row["duration"] for row in enhanced_metadata)
)

    build_video(
        enhanced_metadata, 
        args.video,
        frame_dir,
    )

if __name__ == "__main__":
    main()