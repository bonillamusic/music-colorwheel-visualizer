"""MusicXML and palette helpers used by the tonal-wheel renderer."""
from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple


@dataclass
class NoteRaw:
    start_q: float
    dur_q: float
    midi: int
    voice: str = "1"
    tie_start: bool = False
    tie_stop: bool = False
    letter: str = "C"
    octave: int = 4


@dataclass
class TempoChange:
    at_quarters: float
    bpm: float


STEP_TO_SEMITONE = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)


def xml_pitch_to_midi(step: str, alter: int, octave: int) -> int:
    return (octave + 1) * 12 + STEP_TO_SEMITONE[step] + alter


def parse_musicxml(
    path_xml: Path,
) -> Tuple[List[NoteRaw], List[TempoChange], List[Tuple[float, int]]]:
    root = ET.parse(path_xml).getroot()
    notes: List[NoteRaw] = []
    tempo_map: List[TempoChange] = []
    explicit_key_events: List[Tuple[float, int]] = []

    parts = root.findall("part")
    first_part = True
    for part in parts:
        abs_qpos = 0.0
        current_beats = 4
        current_beat_type = 4
        current_divisions = 1.0
        transpose_semitones = 0

        for measure in part.findall("measure"):
            local_q = 0.0
            local_end_max = 0.0

            attr = measure.find("attributes")
            if attr is not None:
                div = attr.find("divisions")
                if div is not None:
                    try:
                        current_divisions = float(div.text)
                    except Exception:
                        current_divisions = 1.0

                time_el = attr.find("time")
                if time_el is not None:
                    beats = time_el.find("beats")
                    beat_type = time_el.find("beat-type")
                    if beats is not None:
                        current_beats = int(beats.text)
                    if beat_type is not None:
                        current_beat_type = int(beat_type.text)

                trans_el = attr.find("transpose")
                if trans_el is not None:
                    chrom = trans_el.findtext("chromatic")
                    try:
                        transpose_semitones = int(chrom) if chrom is not None else 0
                    except Exception:
                        transpose_semitones = 0

            if first_part and attr is not None:
                key_el = attr.find("key")
                if key_el is not None:
                    fifths = key_el.findtext("fifths")
                    if fifths and fifths.strip():
                        try:
                            explicit_key_events.append((abs_qpos, int(fifths)))
                        except ValueError:
                            pass

            for sound in measure.findall("sound"):
                tempo_attr = sound.get("tempo")
                if tempo_attr is not None:
                    try:
                        tempo_map.append(
                            TempoChange(abs_qpos + local_q, float(tempo_attr))
                        )
                    except Exception:
                        pass

            for direction in measure.findall("direction"):
                direction_type = direction.find("direction-type")
                if direction_type is None:
                    continue
                metronome = direction_type.find("metronome")
                if metronome is None:
                    continue
                per_minute = metronome.findtext("per-minute")
                if per_minute:
                    try:
                        tempo_map.append(
                            TempoChange(abs_qpos + local_q, float(per_minute))
                        )
                    except Exception:
                        pass

            last_start_by_voice: Dict[str, float] = {}
            for element in list(measure):
                tag = element.tag
                if tag in ("attributes", "sound", "direction", "barline"):
                    continue
                if tag == "forward":
                    local_q += (
                        float(element.findtext("duration", "0")) / current_divisions
                    )
                    continue
                if tag == "backup":
                    local_q -= (
                        float(element.findtext("duration", "0")) / current_divisions
                    )
                    if local_q < 0:
                        local_q = 0.0
                    continue
                if tag != "note":
                    continue
                if element.find("rest") is not None:
                    local_q += (
                        float(element.findtext("duration", "0")) / current_divisions
                    )
                    local_end_max = max(local_end_max, local_q)
                    continue

                chord = element.find("chord") is not None
                voice = element.findtext("voice", default="1")
                pitch = element.find("pitch")
                if pitch is None:
                    continue

                step = pitch.findtext("step")
                octave = int(pitch.findtext("octave"))
                alter_el = pitch.find("alter")
                alter = int(alter_el.text) if alter_el is not None else 0
                duration = float(element.findtext("duration", "0"))
                duration_q = duration / current_divisions
                tie_start = tie_stop = False
                for tie in element.findall("tie"):
                    tie_type = tie.get("type", "")
                    if tie_type == "start":
                        tie_start = True
                    elif tie_type == "stop":
                        tie_stop = True

                start_local = (
                    last_start_by_voice.get(voice, local_q) if chord else local_q
                )
                midi = xml_pitch_to_midi(step, alter, octave) + transpose_semitones
                notes.append(
                    NoteRaw(
                        start_q=abs_qpos + start_local,
                        dur_q=duration_q,
                        midi=midi,
                        voice=voice,
                        tie_start=tie_start,
                        tie_stop=tie_stop,
                        letter=step,
                        octave=octave,
                    )
                )
                if not chord:
                    local_q += duration_q
                last_start_by_voice[voice] = start_local
                local_end_max = max(local_end_max, start_local + duration_q)

            abs_qpos += max(
                local_end_max,
                (4.0 / current_beat_type) * current_beats,
            )
        first_part = False

    if not tempo_map:
        tempo_map = [TempoChange(0.0, 60.0)]
    notes = sorted(notes, key=lambda note: (note.start_q, note.midi))

    return notes, tempo_map, explicit_key_events


def quarters_to_seconds_factory(tempo_map: List[TempoChange]):
    tempo_map = sorted(tempo_map, key=lambda tempo: tempo.at_quarters)
    if tempo_map[0].at_quarters > 0:
        tempo_map.insert(0, TempoChange(0.0, tempo_map[0].bpm))

    cumulative_quarters = [tempo_map[0].at_quarters]
    cumulative_seconds = [0.0]
    bpms = [tempo_map[0].bpm]
    for index in range(1, len(tempo_map)):
        q0 = tempo_map[index - 1].at_quarters
        q1 = tempo_map[index].at_quarters
        bpm = tempo_map[index - 1].bpm
        cumulative_quarters.append(q1)
        cumulative_seconds.append(
            cumulative_seconds[-1] + max(0.0, q1 - q0) * (60.0 / bpm)
        )
        bpms.append(tempo_map[index].bpm)

    def q2s(quarters: float) -> float:
        if quarters <= cumulative_quarters[0]:
            return quarters * (60.0 / bpms[0])

        for index in range(1, len(cumulative_quarters)):
            if quarters <= cumulative_quarters[index]:
                q0 = cumulative_quarters[index - 1]
                seconds = cumulative_seconds[index - 1]
                bpm = bpms[index - 1]
                return seconds + (quarters - q0) * (60.0 / bpm)

        q0 = cumulative_quarters[-1]
        seconds = cumulative_seconds[-1]
        bpm = bpms[-1]
        return seconds + (quarters - q0) * (60.0 / bpm)

    return q2s


def merge_tied_notes(notes: List[NoteRaw]) -> List[NoteRaw]:
    if not notes:
        return notes

    notes = sorted(notes, key=lambda note: (note.midi, note.start_q))
    merged: List[NoteRaw] = []
    index = 0
    while index < len(notes):
        current = notes[index]
        total_duration = current.dur_q
        next_index = index + 1
        while next_index < len(notes):
            following = notes[next_index]
            contiguous = (
                abs((current.start_q + total_duration) - following.start_q) < 1e-6
            )
            if (
                following.midi == current.midi
                and contiguous
                and (current.tie_start or following.tie_stop)
            ):
                total_duration += following.dur_q
                next_index += 1
            else:
                break

        merged.append(
            NoteRaw(
                current.start_q,
                total_duration,
                current.midi,
                current.voice,
                letter=current.letter,
                octave=current.octave,
            )
        )
        index = next_index

    return sorted(merged, key=lambda note: (note.start_q, note.midi))


def build_palette_lookup(mapping_json: Path) -> Dict[int, dict]:
    data = json.loads(Path(mapping_json).read_text(encoding="utf-8"))
    by_pitch = {}
    for row in data:
        pitch = int(row["pitch"])
        lightness, chroma, hue = parse_oklch(row["oklch"])
        row["_L"] = lightness
        row["_C"] = chroma
        row["_H"] = hue
        if "hex" not in row or not row["hex"]:
            row["hex"] = oklch_to_hex(lightness, chroma, hue)
        by_pitch[pitch] = row
    return by_pitch


def parse_oklch(value: str) -> Tuple[float, float, float]:
    inside = value.strip()[value.find("(") + 1 : -1].strip()
    lightness, chroma, hue = inside.split()
    return float(lightness), float(chroma), float(hue)


def oklch_to_oklab(
    lightness: float,
    chroma: float,
    hue_degrees: float,
) -> Tuple[float, float, float]:
    hue_radians = math.radians(hue_degrees)
    a = chroma * math.cos(hue_radians)
    b = chroma * math.sin(hue_radians)
    return lightness, a, b


def oklab_to_linear_srgb(
    lightness: float,
    a: float,
    b: float,
) -> Tuple[float, float, float]:
    l_prime = lightness + 0.3963377774 * a + 0.2158037573 * b
    m_prime = lightness - 0.1055613458 * a - 0.0638541728 * b
    s_prime = lightness - 0.0894841775 * a - 1.2914855480 * b
    l = l_prime**3
    m = m_prime**3
    s = s_prime**3
    red = 4.0767416621 * l - 3.3077116621 * m + 0.2309699292 * s
    green = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    blue = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return red, green, blue


def linear_to_srgb(value: float) -> float:
    if value <= 0.0031308:
        return 12.92 * value
    return 1.055 * (value ** (1 / 2.4)) - 0.055


def oklch_to_hex(lightness: float, chroma: float, hue_degrees: float) -> str:
    lightness_oklab, a, b = oklch_to_oklab(
        max(0.0, min(1.0, lightness)),
        chroma,
        hue_degrees,
    )
    red_linear, green_linear, blue_linear = oklab_to_linear_srgb(
        lightness_oklab,
        a,
        b,
    )
    red = linear_to_srgb(max(0.0, min(1.0, red_linear)))
    green = linear_to_srgb(max(0.0, min(1.0, green_linear)))
    blue = linear_to_srgb(max(0.0, min(1.0, blue_linear)))
    return (
        f"#{int(round(red * 255)):02x}"
        f"{int(round(green * 255)):02x}"
        f"{int(round(blue * 255)):02x}"
    )
