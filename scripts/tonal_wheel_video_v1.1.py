#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import subprocess
import os
import time
from pathlib import Path
from PIL import Image
import numpy as np

from render_color_piano_roll_v2_5 import (
    parse_musicxml,
    merge_tied_notes,
    quarters_to_seconds_factory,
    build_palette_lookup,
)

from conic_gradient import (
    render_conic_gradient,
    build_angle_indices,
)

from concurrent.futures import (ProcessPoolExecutor, as_completed)

# ------------------------------------------------------------
# CONFIG
# ------------------------------------------------------------

FPS = 60
WHEEL_ROTATION = 270  # degrees
MAX_FADE_TIME = 0.15 # seconds
FADE_FRACTION = 0.25

WORKER_WHEELS = None
WORKER_PALETTE = None
WORKER_HUES = None
WORKER_FALLBACKS = None
WORKER_PROFILE = {
    "build_stops": 0.0,
    "render_conic_gradient": 0.0,
    "bmp_write": 0.0,
}

PROFILE = {
    "crossfade_open": 0.0,
    "crossfade_blend": 0.0,
    "crossfade_save": 0.0,
}

def init_worker(
        wheels,
        palette,
        hue_by_pc,
        palette_fallbacks,
        width,
        height,
        lut_size,
):
    global WORKER_WHEELS
    global WORKER_PALETTE
    global WORKER_HUES
    global WORKER_FALLBACKS

    WORKER_WHEELS = wheels
    WORKER_PALETTE = palette
    WORKER_HUES = hue_by_pc
    WORKER_FALLBACKS = palette_fallbacks

    build_angle_indices(
        width,
        height,
        WHEEL_ROTATION,
        lut_size,
    )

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

def build_palette_fallbacks(palette):
    fallback = {}

    for pc in range(12):
        candidates = [
            midi
            for midi in palette
            if midi % 12 == pc
        ]

        fallback[pc] = sorted(candidates)

    return fallback

# ------------------------------------------------------------
# slices
# ------------------------------------------------------------

def build_slices(notes, key_events):
    # Collect all slice boundaries
    boundaries = sorted({
        t
        for n in notes
        for t in (n.start_q, n.start_q + n.dur_q)
    })

    # Build note events
    events = []

    for idx, n in enumerate(notes):
        events.append((n.start_q, 1, idx, n)) # start
        events.append((n.start_q + n.dur_q, 0, idx, n)) # end

    # End events before start events at the same timestamp
    events.sort(key=lambda e: (e[0], e[1]))

    active = {}
    event_idx = 0

    # Key-signature sweep state
    key_idx = 0
    current_fifths = 0

    slices = []
    
    for t0, t1 in zip(boundaries, boundaries[1:]):

        # Advance key signature
        while (
            key_idx < len(key_events)
            and key_events[key_idx][0] <= t0
        ):
            current_fifths = key_events[key_idx][1]
            key_idx += 1

        # Advance note events        #
        while (
            event_idx < len(events)
            and events[event_idx][0] <= t0
        ):
            _, typ, note_id, note = events[event_idx]

            if typ == 1:
                active[note_id] = note.midi
            else:
                active.pop(note_id, None)

            event_idx += 1

        slices.append({
            "start_q": t0,
            "end_q": t1,
            "active_midis": tuple(active.values()),
            "fifths": current_fifths,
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
    palette_fallbacks,
):
    active_midis = slice_data["active_midis"]
    fifths = slice_data["fifths"]

    geom = wheel[fifths]

    stops = []
    active_pcs = set()

    for midi in active_midis:

        pc = midi % 12
        active_pcs.add(pc)

        row = palette.get(midi)

        if row is None:
            candidates = palette_fallbacks[pc]

            midi = min(
                candidates,
                key=lambda p: abs(p - midi)
            )

            row = palette[midi]

        stops.append(
            (
                geom[pc],
                (
                    row["_L"],
                    row["_C"],
                    row["_H"],
                ),
            )
        )

    # inactive pitch-class placeholders

    for pc in range(12):

        if pc in active_pcs:
            continue

        stops.append(
            (
                geom[pc],
                (
                    0.0,
                    0.0,
                    hue_by_pc[pc],
                ),
            )
        )

    stops.sort(key=lambda x: x[0])

    first_color = stops[0][1]

    stops.append(
        (
            42,
            first_color,
        )
    )

    return [
        (
            pos * (360.0 / 42.0),
            color,
        )
        for pos, color in stops
    ]

# ------------------------------------------------------------
# frame rendering
# ------------------------------------------------------------

def render_frame(
    stops,
    out_bmp,
    width,
    height,
):
    t0 = time.perf_counter()

    image = render_conic_gradient(
        width,
        height,
        WHEEL_ROTATION,
        stops,
    )

    render_time = time.perf_counter() - t0

    t0 = time.perf_counter()

    image.save(out_bmp, compress_level=0)

    bmp_time = time.perf_counter() - t0

    return render_time, bmp_time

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

    global PROFILE
    PROFILE.setdefault("crossfade_open", 0.0)
    PROFILE.setdefault("crossfade_blend", 0.0)
    PROFILE.setdefault("crossfade_save", 0.0)

    t0 = time.perf_counter()

    img_a = Image.open(image_a).convert("RGB")
    img_b = Image.open(image_b).convert("RGB")

    PROFILE["crossfade_open"] += (time.perf_counter() - t0)

    generated = []

    for i in range(1, transition_frames + 1):
        alpha = i / (transition_frames + 1)

        t0 = time.perf_counter()
        blended = Image.blend(img_a, img_b, alpha)
        PROFILE["crossfade_blend"] += (time.perf_counter() - t0)

        out_path = output_dir / (f"frame_{frame_index:06d}.bmp")

        t0 = time.perf_counter()
        blended.save(out_path, compress_level=0)
        PROFILE["crossfade_save"] += (time.perf_counter() - t0)

        generated.append(out_path)
        frame_index += 1

    return generated, frame_index

def render_slice_worker(args):

    index, slice_data, frame_dir, width, height = args
    
    t0 = time.perf_counter()

    stops = build_stops(
        slice_data,
        WORKER_WHEELS,
        WORKER_PALETTE,
        WORKER_HUES,
        WORKER_FALLBACKS,
    )

    build_stops_time = time.perf_counter() - t0

    bmp = Path(frame_dir) / (f"frame_{index:06d}.bmp")

    render_time, bmp_time = render_frame(
        stops,
        bmp,
        width,
        height,
    )

    return {
        "bmp": str(bmp),
        "build_stops": build_stops_time,
        "render": render_time,
        "bmp_write": bmp_time,
    }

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

    ffmpeg_start = time.perf_counter()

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

    ffmpeg_time = (
        time.perf_counter() - ffmpeg_start
    )

    print(
    f"\nFFmpeg encode took "
    f"{ffmpeg_time:.2f} seconds"
    )
    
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

    ap.add_argument(
        "--lut_size",
        type=int,
        default=4096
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

    palette_fallbacks = build_palette_fallbacks(palette)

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

    for bmp in frame_dir.glob("frame_*.bmp"):
        bmp.unlink()

    metadata = []

    print()
    print("Rendering frames...")
    print()

    work_items = [
        (
            i,
            s,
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
            "frame": str(frame_dir / f"frame_{i:06d}.bmp"),
            "duration": end_sec - start_sec,
            "start": start_sec,
            "end": end_sec,
            "fifths": s["fifths"],
        })

    workers = max(1, os.cpu_count() - 1)

    render_start = time.perf_counter()

    with ProcessPoolExecutor(
        max_workers=workers,
        initializer=init_worker,
        initargs=(
            wheels,
            palette,
            hue_by_pc,
            palette_fallbacks,
            args.width,
            args.height,
            args.lut_size,
        ),
    ) as executor:
        futures = [
            executor.submit(render_slice_worker, item)
            for item in work_items
        ]

        total_build_stops = 0.0
        total_render = 0.0
        total_bmp_write = 0.0
        completed = 0

        for future in as_completed(futures):
            result = future.result()

            total_build_stops += result["build_stops"]
            total_render += result["render"]
            total_bmp_write += result["bmp_write"]

            completed += 1
            if (completed == 1 or completed % 25 == 0 or completed == len(futures)):
                print(f"Rendered {completed} of {len(futures)} frames")

    print(
        f"\nRendering took "
        f"{time.perf_counter() - render_start:.1f} seconds"
    )
    print()
    print("Rendering breakdown:")
    print(f"  build_stops:          {total_build_stops:.2f}s")
    print(f"  render_conic_gradient:{total_render:.2f}s")
    print(f"  bmp_write:            {total_bmp_write:.2f}s")
    print()

    rendered_frames = sorted(frame_dir.glob("frame_*.bmp"))

    enhanced_metadata = []

    new_frame_index = len(rendered_frames)

    print()
    print("Generating crossfade frames...")
    print()

    total_pairs = len(metadata) - 1

    crossfade_start = time.perf_counter()        

    for i in range(len(metadata)):

        if(i < total_pairs and (i == 0 or i % 25 == 0 or i == total_pairs - 1)):
            print(f"Generating crossfade frames for slice {i + 1} of {total_pairs}")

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

    crossfade_time = (
        time.perf_counter() - crossfade_start
    )

    print(
    f"\nCrossfade generation took "
    f"{crossfade_time:.2f} seconds"
)

    print()
    print("Crossfade breakdown:")
    print(f"  open:  {PROFILE['crossfade_open']:.2f}s")
    print(f"  blend: {PROFILE['crossfade_blend']:.2f}s")
    print(f"  save:  {PROFILE['crossfade_save']:.2f}s")
    print()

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