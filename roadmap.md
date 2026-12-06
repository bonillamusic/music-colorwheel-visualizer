## Priority List
1. Use all available CPU cores (benchmark)
2. Reduce ProcessPool pickling using worker initialization
3. Store active MIDI values instead of note objects

4. Precompute nearest palette lookups
5. Add caching for stop-generation structures
6. Consider piping BMPs directly to FFmpeg (to save writes)





# Make chunk crossfading recursive
Level 0
-------
Frames
    ↓
Chunks

Level 1
-------
Chunks
    ↓
Groups

Level 2
-------
Groups
    ↓
Final Video

merge_videos(
    video_metadata,
    output_video,
)

where video_metadata = [
    {
        "video": ...,
        "duration": ...,
    }
]

and the helper:
- applies tpad
- applies chunk-level xfades
- preserves duration

regardless of whether the inputs are chunks or groups (chunks of chunks).


# Frame metadata structure
------------------------
Represents a single rendered harmonic slice.

Example:

{
 "frame": "/output/frame_000123.bmp",
 "duration": 0.250,
}

Fields:

frame
 Path to rendered BMP frame.

duration
 Playback duration in seconds.

# Chunk metadata structure
 ------------------------
 Represents an encoded chunk video produced by
 render_chunk().

 Example:

 {
     "video": "/output/chunk_0003.mkv",
     "duration": 57.5,
 }

 Fields:

 video
     Path to encoded chunk video.

 duration
     Original musical duration represented by
     the chunk, prior to chunk-level xfades.


 IMPORTANT:

 Chunk metadata durations represent the original
 musical duration of each chunk.

 Chunk-level xfades use tpad so overlap time is
 consumed from cloned tail frames rather than
 shortening the musical timeline.
