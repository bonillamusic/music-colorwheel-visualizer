#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import subprocess
import os
import time
import shutil
import zipfile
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
FFMPEG_PRESET = "ultrafast" # Encoding preset; ≈30% faster in benchmark vs. default but makes large files.

FPS = 60
WHEEL_ROTATION = 270  # degrees
MAX_FADE_FRAMES = 9 # frames
MAX_FADE_TIME = MAX_FADE_FRAMES / FPS
FADE_FRACTION = 0.8 # tested to work at 0.45 and above, no idea why ngl

WORKER_WHEELS = None
WORKER_PALETTE = None
WORKER_HUES = None
WORKER_FALLBACKS = None
WORKER_PROFILE = {
    "build_stops": 0.0,
    "render_conic_gradient": 0.0,
    "png_write": 0.0,
}

CHUNK_SIZE = 100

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

def archive_frames(frame_dir):
    frame_dir = Path(frame_dir)

    archive_path = (
        frame_dir
        / "frames.zip"
    )

    png_files = sorted(
        frame_dir.glob("*.png")
    )

    if not png_files:

        print(
            "No PNG frames found."
        )

        return

    progress_width = 30
    print()
    print(
        f"\rArchiving frames: "
        f"[{'-' * progress_width}] 0/{len(png_files)}",
        end="",
        flush=True,
    )

    with zipfile.ZipFile(
        archive_path,
        "w",
        compression=zipfile.ZIP_DEFLATED,
    ) as archive:

        for completed, png_file in enumerate(png_files, start=1):

            archive.write(
                png_file,
                arcname=png_file.name,
            )

            filled = int(progress_width * completed / len(png_files))
            bar = "#" * filled + "-" * (progress_width - filled)
            print(
                f"\rArchiving frames: "
                f"[{bar}] {completed}/{len(png_files)}",
                end="",
                flush=True,
            )

    print()
    print(
        f"Archive written to "
        f"{archive_path.name}"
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
        round(t, 12)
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
    out_png,
    width,
    height,
    frame_index,
    test_mode,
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

    if test_mode:
        from PIL import ImageDraw, ImageFont

        font_size = max(1, int(min(width, height) * 0.05))
        font = ImageFont.load_default(size=font_size)
        draw = ImageDraw.Draw(image)
        draw.text(
            (20,20),
            str(frame_index),
            fill=(255, 255, 255),
            font=font,
        )

    image.save(out_png)

    png_time = time.perf_counter() - t0

    return render_time, png_time

def render_slice_worker(args):

    index, slice_data, frame_dir, width, height, test_mode = args
    
    t0 = time.perf_counter()

    stops = build_stops(
        slice_data,
        WORKER_WHEELS,
        WORKER_PALETTE,
        WORKER_HUES,
        WORKER_FALLBACKS,
    )

    build_stops_time = time.perf_counter() - t0

    png = Path(frame_dir) / (f"frame_{index:06d}.png")

    render_time, png_time = render_frame(
        stops,
        png,
        width,
        height,
        index,
        test_mode,
    )

    return {
        "png": str(png),
        "build_stops": build_stops_time,
        "render": render_time,
        "png_write": png_time,
    }

# ------------------------------------------------------------
# video
# ------------------------------------------------------------

def render_chunk(
    metadata,
    output_video,
    frame_dir,
):
    
    # Extend each input by its outgoing fade duration so the overlap has time to render.
    # Special case: chunk contains only one slice.

    if len(metadata) == 1:
        row = metadata[0]

        cmd = [
            "ffmpeg",
            "-y",
            "-loop", "1",
            "-t", f"{row['duration']:.9f}",
            "-i", row["frame"],
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            output_video,
        ]

        ffmpeg_start = time.perf_counter()

        subprocess.run(
            cmd,
            check=True,
        )

        ffmpeg_time = (
            time.perf_counter()
            - ffmpeg_start
        )

        print(
            f"Rendered single-slice chunk "
            f"in {ffmpeg_time:.2f}s"
        )

        return

    print()
    print(f"Using {len(metadata)} slices")
    print()

    #
    # Calculate fade durations.
    #
    fade_durations = []

    for i in range(len(metadata) - 1):

        current_duration = (
            metadata[i]["duration"]
        )

        next_duration = (
            metadata[i + 1]["duration"]
        )

        fade_time = min(
            MAX_FADE_TIME,
            min(
                current_duration,
                next_duration,
            ) * FADE_FRACTION,
        )

        fade_durations.append(
            fade_time
        )

    #
    # Last clip has no outgoing fade.
    #
    fade_durations.append(0.0)

    cmd = [
        "ffmpeg",
        "-y",
    ]

    #
    # Build FFmpeg inputs.
    #
    # IMPORTANT:
    # Input duration is extended by the
    # outgoing fade duration.
    #
    for i, row in enumerate(metadata):

        input_duration = (
            row["duration"]
            + fade_durations[i]
        )

        cmd.extend([
            "-loop", "1",
            "-t", f"{input_duration:.9f}",
            "-i", row["frame"],
        ])

    #
    # Build xfade graph.
    #
    filter_parts = []

    #
    # First transition.
    #
    offset = metadata[0]["duration"]

    filter_parts.append(
        "[0:v][1:v]"
        f"xfade=transition=fade:"
        f"duration={fade_durations[0]}:"
        f"offset={offset}"
        "[v1]"
    )

    running_offset = offset

    #
    # Remaining transitions.
    #
    for i in range(1, len(metadata) - 1):

        running_offset +=metadata[i]["duration"]

        filter_parts.append(
            f"[v{i}][{i+1}:v]"
            f"xfade=transition=fade:"
            f"duration={fade_durations[i]}:"
            f"offset={running_offset}"
            f"[v{i+1}]"
        )

    filter_graph = ";".join(
        filter_parts
    )

    original_duration = sum(
        row["duration"]
        for row in metadata
    )

    total_fade_time = sum(
        fade_durations[:-1]
    )

    graph_file = (
        Path(frame_dir)
        / f"{Path(output_video).stem}_filter.txt"
    )

    graph_file.write_text(
        "\n".join([
            f"Chunk file: {Path(output_video).name}",
            f"Slice count: {len(metadata)}",
            f"Original duration: {original_duration:.12f}",
            f"Total fade time: {total_fade_time:.12f}",
            "",
            filter_graph,
        ]),
        encoding="utf-8",
    )

    cmd.extend([
        "-filter_complex",
        filter_graph,
        "-map",
        f"[v{len(metadata)-1}]",
        "-c:v",
        "libx264",
        "-preset",
        FFMPEG_PRESET,
        "-pix_fmt",
        "yuv420p",
        output_video,
    ])

    total_fade_time = 0.0

    ffmpeg_start = (
        time.perf_counter()
    )

    subprocess.run(
        cmd,
        check=True,
    )

    ffmpeg_time = (
        time.perf_counter()
        - ffmpeg_start
    )

    chunk_duration = sum(
        row["duration"]
        for row in metadata
    )

    print(
        f"{Path(output_video).name}: "
        f"duration = {chunk_duration:.2f}s"
        f"encode = {ffmpeg_time:.2f}s"
    )

def crossfade_chunk_videos(
    chunk_metadata,
    output_video,
    frame_dir,
):
    #
    # Special case:
    # Only one chunk was rendered.
    #
    if len(chunk_metadata) == 1:

        shutil.copy2(
            chunk_metadata[0]["video"],
            output_video,
        )

        return

    chunk_fade_time = (
        MAX_FADE_FRAMES / FPS
    )

    cmd = [
        "ffmpeg",
        "-y",
    ]

    #
    # Add chunk videos as inputs.
    #
    for row in chunk_metadata:

        cmd.extend([
            "-i",
            row["video"],
        ])

    filter_parts = []

    #
    # Pad every chunk except the final one.
    #
    last_index = (
        len(chunk_metadata) - 1
    )

    for i in range(last_index):

        filter_parts.append(
            f"[{i}:v]"
            f"tpad="
            f"stop_mode=clone:"
            f"stop_duration={chunk_fade_time}"
            f"[p{i}]"
        )

    #
    # First xfade.
    #
    offset = (
        chunk_metadata[0]["duration"]
        - chunk_fade_time
    )

    filter_parts.append(
        "[p0][p1]"
        f"xfade=transition=fade:"
        f"duration={chunk_fade_time}:"
        f"offset={offset}"
        "[v1]"
    )

    running_duration = (
        chunk_metadata[0]["duration"]
        + chunk_metadata[1]["duration"]
    )

    #
    # Remaining xfades.
    #
    for i in range(
        1,
        len(chunk_metadata) - 1,
    ):

        offset = (
            running_duration
            - chunk_fade_time
        )

        #
        # Final transition uses the
        # raw final chunk stream.
        #
        if i + 1 == last_index:

            next_stream = (
                f"[{last_index}:v]"
            )

        else:

            next_stream = (
                f"[p{i+1}]"
            )

        filter_parts.append(
            f"[v{i}]"
            f"{next_stream}"
            f"xfade=transition=fade:"
            f"duration={chunk_fade_time}:"
            f"offset={offset}"
            f"[v{i+1}]"
        )

        if i < len(chunk_metadata) - 2:

            running_duration += (
                chunk_metadata[i + 1]["duration"]
            )

    filter_graph = ";".join(
        filter_parts
    )

    graph_file = (
        Path(frame_dir)
        / "final_video_filter.txt"
    )

    graph_file.write_text(
        filter_graph,
        encoding="utf-8",
    )

    cmd.extend([
        "-filter_complex",
        filter_graph,
        "-map",
        f"[v{last_index}]",
        "-c:v",
        "libx264",
        "-preset",
        FFMPEG_PRESET,
        "-pix_fmt",
        "yuv420p",
        output_video,
    ])

    subprocess.run(
        cmd,
        check=True,
    )

    #
    # If chunk_metadata becomes too large for a
    # single FFmpeg command, recursively render
    # intermediate chunk groups using the same
    # crossfade helper.
    #

def build_video(
    metadata,
    output_video,
    frame_dir,
):
    chunks = [
        metadata[i:i + CHUNK_SIZE]
        for i in range(
            0,
            len(metadata),
            CHUNK_SIZE,
        )
    ]

    print()
    print(f"Rendering {len(chunks)} chunks...")
    print()

    chunk_start = time.perf_counter()
    
    # Step 1: Render chunks
    chunk_metadata = []

    for chunk_index, chunk in enumerate(chunks):

        chunk_file = (
            Path(frame_dir)
            / f"chunk_{chunk_index:04d}.mkv"
        )

        print(
            f"Rendering chunk "
            f"{chunk_index + 1}"
            f"/{len(chunks)}"
        )

        chunk_duration = sum(
            row["duration"]
            for row in chunk
        )

        render_chunk(
            chunk,
            str(chunk_file),
            frame_dir,
        )

        chunk_metadata.append({
            "video": str(chunk_file),
            "duration": chunk_duration
        })

    chunk_time = (
        time.perf_counter()
        - chunk_start
    )

    print()
    print(
        f"Chunk rendering took "
        f"{chunk_time:.2f} seconds"
    )


    crossfade_chunk_videos(
        chunk_metadata,
        output_video,
        frame_dir,
    )

    archive_frames(frame_dir)

    for path in frame_dir.glob("*.png"):
        path.unlink()

    for path in frame_dir.glob("*.txt"):
            path.unlink()

    for item in chunk_metadata:

        Path(
            item["video"]
        ).unlink(
            missing_ok=True
        )

    print()
    print(
        f"Final video written to "
        f"{output_video}"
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

    ap.add_argument(
        "--test_mode",
        choices=("True", "False"),
        default="False",
    )

    args = ap.parse_args()
    test_mode = args.test_mode == "True"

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

    # Removes all files from previous runs.

    for item in frame_dir.iterdir():
        if item.is_file():
            item.unlink()
        elif item.is_dir():
            shutil.rmtree(item)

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
            test_mode,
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

    workers = min(
        8,
        os.cpu_count(),
    )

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
        total_png_write = 0.0
        completed = 0

        for future in as_completed(futures):
            result = future.result()

            total_build_stops += result["build_stops"]
            total_render += result["render"]
            total_png_write += result["png_write"]

            completed += 1
            progress_width = 30
            filled = int(progress_width * completed / len(futures))
            bar = "#" * filled + "-" * (progress_width - filled)
            print(
                f"\rRendering frames: [{bar}] {completed}/{len(futures)}",
                end="",
                flush=True,
            )

    print()
    print(
        f"Workers: {workers}"
    )
    print(
        f"\nFrame rendering took "
        f"{time.perf_counter() - render_start:.2f} seconds"
    )
    print()
    print("Rendering breakdown:")
    print(f"  build_stops:          {total_build_stops:.2f}s")
    print(f"  render_conic_gradient:{total_render:.2f}s")
    print(f"  png_write:            {total_png_write:.2f}s")
    print()

    print()
    print("Building MKV...")
    print()

    original_duration = sum(row["duration"] for row in metadata)

    print()
    print(f"Original duration: {original_duration:.3f} seconds")
    print()

    print(f"Last metadata end: "
          f"{metadata[-1]['end']:.3f}")

    build_video(
        metadata, 
        args.video,
        frame_dir,
    )

if __name__ == "__main__":
    main()