
#!/usr/bin/env python3
"""
Render a color piano roll from MusicXML using an OKLCH↔MIDI palette.
Version 2.5 — Score-accurate (63-lane diatonic+octave)
 • Score order (no playback unfolding)
 • 63 vertical lanes: 7 letters (C–B) × octaves 0..8; alterations shown by color only
 • Legends only where measures explicitly contain <attributes><key>
 • Double barlines for <bar-style> light-heavy and heavy-light; volta symbols at <ending>
 • Active/Scale mix strips preserved; color pipeline unchanged
"""
from __future__ import annotations
import argparse
import json
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

# ---------- Defaults ----------
ALPHA = 0.85
PX_PER_S = 320
PX_PER_SEMITONE = 14  # reused as lane height
VOICE_OFFSET = 0.0    # optional per-voice nudge in lane units
SHOW_BAR_BEAT_GRID = True
SHOW_BAR_NUMBERS = True
BAR_NUMBER_INTERVAL = 1
BAR_NUMBER_DY = 12
SHOW_MIX_STRIP = True
MIX_HEIGHT = 50
LEGEND_HEIGHT = 24
BG_COLOR = '#0d0d0f'
MARGIN = (90, 20, 40, 40)  # left, right, bottom, top

# ---------- Data ----------
@dataclass
class NoteRaw:
    start_q: float
    dur_q: float
    midi: int
    voice: str = "1"
    tie_start: bool = False
    tie_stop: bool = False
    # diatonic+octave info (from MusicXML spelling)
    letter: str = "C"   # 'C'..'B'
    octave: int = 4

@dataclass
class TempoChange:
    at_quarters: float
    bpm: float

# (q_meas_start, beats, beat_type, meas_no_str)
MeasureStart = Tuple[float, int, int, str]

STEP_TO_SEMITONE = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)

def xml_pitch_to_midi(step: str, alter: int, octave: int) -> int:
    return (octave + 1) * 12 + STEP_TO_SEMITONE[step] + alter

# ---------- Lane mapping (7 letters × octaves 0..8 = 63 lanes) ----------
LANE_ORDER = ['C','D','E','F','G','A','B']
LETTER_TO_ROW = {L:i for i, L in enumerate(LANE_ORDER)}
OCT_MIN, OCT_MAX = 0, 8
ROWS_TOTAL = (OCT_MAX - OCT_MIN + 1) * len(LANE_ORDER)  # 63
Y_PER_LANE = PX_PER_SEMITONE

def lane_index(letter: str, octave: int) -> int:
    oi = max(OCT_MIN, min(OCT_MAX, int(octave))) - OCT_MIN
    li = LETTER_TO_ROW.get(letter, 0)
    return oi * 7 + li

# ---------- Barline helpers ----------
from typing import Set as _Set

def _parse_barline_features(measure_el) -> Tuple[Optional[str], Optional[str], _Set[int]]:
    left_style: Optional[str] = None
    right_style: Optional[str] = None
    start_nums: _Set[int] = set()
    for bl in measure_el.findall('barline'):
        loc = bl.get('location', '')
        bs = bl.find('bar-style')
        if bs is not None and bs.text:
            if loc in ('left', ''):
                left_style = bs.text.strip()
            elif loc == 'right':
                right_style = bs.text.strip()
        ending = bl.find('ending')
        if ending is not None and loc in ('left', ''):
            if ending.get('type', '') == 'start':
                num_txt = (ending.get('number', '') or '').replace(' ', '')
                nums: _Set[int] = set()
                for tok in num_txt.split(','):
                    if not tok:
                        continue
                    if '-' in tok:
                        a,b = tok.split('-',1)
                        if a.isdigit() and b.isdigit():
                            nums.update(range(int(a), int(b)+1))
                    elif tok.isdigit():
                        nums.add(int(tok))
                start_nums |= nums
    return left_style, right_style, start_nums

# ---------- Parser (score order; barlines/voltas; explicit keys) ----------

def parse_musicxml(path_xml: Path) -> Tuple[
    List[NoteRaw], List[MeasureStart], List[TempoChange],
    List[Optional[str]], List[Optional[str]], List[Tuple[float,int]]
]:
    root = ET.parse(path_xml).getroot()
    notes: List[NoteRaw] = []
    measure_starts: List[MeasureStart] = []
    tempo_map: List[TempoChange] = []

    parts = root.findall('part')
    right_styles_by_measure: List[Optional[str]] = []
    left_styles_by_measure: List[Optional[str]] = []
    volta_texts: List[Optional[str]] = []
    explicit_key_events: List[Tuple[float,int]] = []

    first_part = True
    for part in parts:
        abs_qpos = 0.0
        current_beats = 4
        current_beat_type = 4
        current_divisions = 1.0
        transpose_semitones = 0

        for measure in part.findall('measure'):
            meas_no_str = measure.get('number', '')
            local_q = 0.0
            local_end_max = 0.0

            # attributes
            attr = measure.find('attributes')
            if attr is not None:
                div = attr.find('divisions')
                if div is not None:
                    try: current_divisions = float(div.text)
                    except Exception: current_divisions = 1.0
                time_el = attr.find('time')
                if time_el is not None:
                    b = time_el.find('beats'); bt = time_el.find('beat-type')
                    if b is not None: current_beats = int(b.text)
                    if bt is not None: current_beat_type = int(bt.text)
                trans_el = attr.find('transpose')
                if trans_el is not None:
                    chrom = trans_el.findtext('chromatic')
                    try: transpose_semitones = int(chrom) if chrom is not None else 0
                    except Exception: transpose_semitones = 0

            # FIRST part: register measure start and barline features; explicit keys
            if first_part:
                measure_starts.append((abs_qpos, current_beats, current_beat_type, meas_no_str))
                left_style, right_style, start_voltas = _parse_barline_features(measure)
                left_styles_by_measure.append(left_style)
                right_styles_by_measure.append(right_style)
                volta_texts.append((",".join(str(n) for n in sorted(start_voltas)) + ".") if start_voltas else None)
                if attr is not None:
                    key_el = attr.find('key')
                    if key_el is not None:
                        f_txt = key_el.findtext('fifths')
                        if f_txt and f_txt.strip():
                            try:
                                explicit_key_events.append((abs_qpos, int(f_txt)))
                            except: pass

            # tempos
            for sound in measure.findall('sound'):
                tempo_attr = sound.get('tempo')
                if tempo_attr is not None:
                    try: tempo_map.append(TempoChange(abs_qpos + local_q, float(tempo_attr)))
                    except Exception: pass
            for direction in measure.findall('direction'):
                dt = direction.find('direction-type')
                if dt is not None:
                    metr = dt.find('metronome')
                    if metr is not None:
                        per_min = metr.findtext('per-minute')
                        if per_min:
                            try: tempo_map.append(TempoChange(abs_qpos + local_q, float(per_min)))
                            except Exception: pass

            last_start_by_voice: Dict[str, float] = {}
            for el in list(measure):
                tag = el.tag
                if tag in ('attributes','sound','direction','barline'):
                    continue
                if tag == 'forward':
                    local_q += float(el.findtext('duration', '0')) / current_divisions
                    continue
                if tag == 'backup':
                    local_q -= float(el.findtext('duration', '0')) / current_divisions
                    if local_q < 0: local_q = 0.0
                    continue
                if tag != 'note':
                    continue
                if el.find('rest') is not None:
                    local_q += float(el.findtext('duration', '0')) / current_divisions
                    local_end_max = max(local_end_max, local_q)
                    continue

                chord = el.find('chord') is not None
                voice = el.findtext('voice', default='1')
                pitch_el = el.find('pitch')
                if pitch_el is None: continue
                step = pitch_el.findtext('step')
                octave = int(pitch_el.findtext('octave'))
                alter_el = pitch_el.find('alter')
                alter = int(alter_el.text) if alter_el is not None else 0
                dur_div = float(el.findtext('duration', '0'))
                dur_q = dur_div / current_divisions
                tie_start = tie_stop = False
                for tie in el.findall('tie'):
                    ttype = tie.get('type', '')
                    if ttype == 'start': tie_start = True
                    elif ttype == 'stop': tie_stop = True
                start_local = last_start_by_voice.get(voice, local_q) if chord else local_q
                midi = xml_pitch_to_midi(step, alter, octave) + transpose_semitones
                notes.append(NoteRaw(start_q=abs_qpos + start_local, dur_q=dur_q, midi=midi,
                                     voice=voice, tie_start=tie_start, tie_stop=tie_stop,
                                     letter=step, octave=octave))
                if not chord: local_q += dur_q
                last_start_by_voice[voice] = start_local
                local_end_max = max(local_end_max, start_local + dur_q)

            abs_qpos += max(local_end_max, (4.0/current_beat_type)*current_beats)
        first_part = False

    if not tempo_map:
        tempo_map = [TempoChange(0.0, 60.0)]
    notes = sorted(notes, key=lambda n: (n.start_q, n.midi))

    # boundary styles per vertical boundary
    boundary_styles: List[Optional[str]] = []
    n_meas = len(measure_starts)
    for i in range(n_meas + 1):
        if i == 0:
            style = left_styles_by_measure[0] if left_styles_by_measure else None
        elif i == n_meas:
            style = right_styles_by_measure[-1] if right_styles_by_measure else None
        else:
            style = right_styles_by_measure[i-1] if right_styles_by_measure[i-1] else left_styles_by_measure[i]
        boundary_styles.append(style)

    return notes, measure_starts, tempo_map, boundary_styles, volta_texts, explicit_key_events

# ---------- Quarters → seconds ----------
@dataclass
class KeyEvent:
    at_quarters: float
    fifths: int

def quarters_to_seconds_factory(tempo_map: List[TempoChange]):
    tm = sorted(tempo_map, key=lambda t: t.at_quarters)
    if tm[0].at_quarters > 0:
        tm.insert(0, TempoChange(0.0, tm[0].bpm))
    cumul_q = [tm[0].at_quarters]
    cumul_s = [0.0]
    bpms = [tm[0].bpm]
    for i in range(1, len(tm)):
        q0 = tm[i-1].at_quarters
        q1 = tm[i].at_quarters
        bpm = tm[i-1].bpm
        cumul_q.append(q1)
        cumul_s.append(cumul_s[-1] + max(0.0, (q1-q0)) * (60.0/bpm))
        bpms.append(tm[i].bpm)
    def q2s(q: float) -> float:
        if q <= cumul_q[0]:
            return (q - 0.0) * (60.0 / bpms[0])
        for i in range(1, len(cumul_q)):
            if q <= cumul_q[i]:
                q0 = cumul_q[i-1]; s0 = cumul_s[i-1]; bpm = bpms[i-1]
                return s0 + (q - q0) * (60.0 / bpm)
        q0 = cumul_q[-1]; s0 = cumul_s[-1]; bpm = bpms[-1]
        return s0 + (q - q0) * (60.0 / bpm)
    return q2s

# ---------- Tie merging ----------

def merge_tied_notes(notes: List[NoteRaw]) -> List[NoteRaw]:
    if not notes:
        return notes
    notes = sorted(notes, key=lambda n: (n.midi, n.start_q))
    merged: List[NoteRaw] = []
    i = 0
    while i < len(notes):
        cur = notes[i]
        total = cur.dur_q
        j = i + 1
        while j < len(notes):
            nxt = notes[j]
            contiguous = abs((cur.start_q + total) - nxt.start_q) < 1e-6
            if nxt.midi == cur.midi and contiguous and (cur.tie_start or nxt.tie_stop):
                total += nxt.dur_q
                j += 1
            else:
                break
        merged.append(NoteRaw(cur.start_q, total, cur.midi, cur.voice, letter=cur.letter, octave=cur.octave))
        i = j
    return sorted(merged, key=lambda n: (n.start_q, n.midi))

# ---------- Palette & OKLCH ----------

def build_palette_lookup(mapping_json: Path) -> Dict[int, dict]:
    data = json.loads(Path(mapping_json).read_text(encoding='utf-8'))
    by_pitch = {}
    for row in data:
        p = int(row['pitch'])
        L, C, H = parse_oklch(row['oklch'])
        row['_L'] = L; row['_C'] = C; row['_H'] = H
        if 'hex' not in row or not row['hex']:
            row['hex'] = oklch_to_hex(L, C, H)
        by_pitch[p] = row
    return by_pitch

def parse_oklch(s: str) -> Tuple[float,float,float]:
    s = s.strip()
    inside = s[s.find('(')+1:-1].strip()
    parts = inside.split()
    L = float(parts[0]); C = float(parts[1]); H = float(parts[2])
    return L, C, H

def oklch_to_oklab(L: float, C: float, H_deg: float) -> Tuple[float,float,float]:
    h = math.radians(H_deg)
    a = C * math.cos(h)
    b = C * math.sin(h)
    return L, a, b

def oklab_to_linear_srgb(L: float, a: float, b: float) -> Tuple[float,float,float]:
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l = l_ ** 3
    m = m_ ** 3
    s = s_ ** 3
    r = +4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    b = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return r, g, b

def linear_to_srgb(x: float) -> float:
    if x <= 0.0031308: return 12.92*x
    return 1.055*(x**(1/2.4)) - 0.055

def oklch_to_hex(L: float, C: float, H_deg: float) -> str:
    L_oklab, a, b = oklch_to_oklab(max(0.0, min(1.0, L)), C, H_deg)
    r_lin,g_lin,b_lin = oklab_to_linear_srgb(L_oklab, a, b)
    r = linear_to_srgb(max(0.0, min(1.0, r_lin)))
    g = linear_to_srgb(max(0.0, min(1.0, g_lin)))
    b = linear_to_srgb(max(0.0, min(1.0, b_lin)))
    return f"#{int(round(r*255)):02x}{int(round(g*255)):02x}{int(round(b*255)):02x}"

# ---------- Grid with double bars & volta ----------

def draw_bar_beat_grid_with_numbers(
    ax,
    q2s_func,
    measure_starts: List[MeasureStart],
    start_min_s: float,
    px_per_s: int,
    height_px: int,
    margin: Tuple[int, int, int, int],
    *,
    boundary_styles: Optional[List[Optional[str]]] = None,
    volta_texts: Optional[List[Optional[str]]] = None,
    beat_alpha: float = 0.10,
    measure_alpha: float = 0.18,
    linewidth_beat: float = 1.0,
    linewidth_measure: float = 1.6,
    bar_number_interval: int = 1,
    bar_number_dy_px: int = 12,
    bar_number_color = (1, 1, 1, 0.8),
    bar_number_fontsize: int = 9,
):
    left, right, bottom, top = margin
    y_text = height_px - top + bar_number_dy_px
    y_volta = y_text + 10

    def draw_boundary_line(x, style: Optional[str]):
        if style == 'light-heavy':
            ax.add_line(plt.Line2D([x-2, x-2], [bottom, height_px-top], color=(1,1,1,0.65), linewidth=1.2))
            ax.add_line(plt.Line2D([x,   x  ], [bottom, height_px-top], color=(1,1,1,0.95), linewidth=2.6))
        elif style == 'heavy-light':
            ax.add_line(plt.Line2D([x-2, x-2], [bottom, height_px-top], color=(1,1,1,0.95), linewidth=2.6))
            ax.add_line(plt.Line2D([x,   x  ], [bottom, height_px-top], color=(1,1,1,0.65), linewidth=1.2))
        else:
            ax.add_line(plt.Line2D([x, x], [bottom, height_px-top], color=(1,1,1,measure_alpha), linewidth=linewidth_measure))

    for idx, (q_meas, beats, beat_type, meas_no_str) in enumerate(measure_starts):
        beat_len_q = 4.0 / float(beat_type)
        x_meas = left + (q2s_func(q_meas) - start_min_s) * px_per_s
        style_here = boundary_styles[idx] if (boundary_styles and idx < len(boundary_styles)) else None
        draw_boundary_line(x_meas, style_here)

        if ((idx) % max(1, bar_number_interval) == 0):
            label = meas_no_str if meas_no_str else str(idx+1)
            ax.text(x_meas, y_text, label, color=bar_number_color, fontsize=bar_number_fontsize, ha='center', va='bottom')

        if volta_texts and idx < len(volta_texts) and volta_texts[idx]:
            ax.text(x_meas, y_volta, volta_texts[idx], color=(1,1,1,0.9), fontsize=bar_number_fontsize,
                    ha='center', va='bottom', bbox=dict(boxstyle='round,pad=0.2', fc=(0,0,0,0.25), ec=(1,1,1,0.35), linewidth=0.7))

        for b in range(1, int(beats)):
            q_this = q_meas + b * beat_len_q
            x = left + (q2s_func(q_this) - start_min_s) * px_per_s
            ax.add_line(plt.Line2D([x, x], [bottom, height_px - top], color=(1,1,1,beat_alpha), linewidth=linewidth_beat))

    # final right boundary
    if measure_starts:
        q_last, beats, beat_type, _ = measure_starts[-1]
        beat_len_q = 4.0 / float(beat_type)
        q_end = q_last + beats * beat_len_q
        x_end = left + (q2s_func(q_end) - start_min_s) * px_per_s
        style_last = boundary_styles[len(measure_starts)] if (boundary_styles and len(boundary_styles) > len(measure_starts)) else None
        draw_boundary_line(x_end, style_last)

# ---------- Mix strip helpers ----------

def build_beat_boundaries_seconds(measure_starts: List[MeasureStart], q2s, start_min_s: float, end_max_s: float) -> List[float]:
    boundaries = []
    for (q_meas, beats, beat_type, _) in measure_starts:
        beat_len_q = 4.0 / float(beat_type)
        for b in range(beats):
            q = q_meas + b * beat_len_q
            boundaries.append(q2s(q))
    if measure_starts:
        q_last, beats, beat_type, _ = measure_starts[-1]
        beat_len_q = 4.0 / float(beat_type)
        boundaries.append(q2s(q_last + beats * beat_len_q))
    boundaries = [t for t in boundaries if start_min_s - 1e-9 <= t <= end_max_s + 1e-9]
    boundaries = sorted(set(boundaries))
    return boundaries

# ---------- Active mix renderer (63 lanes) ----------

def render_piano_roll(
    notes: List[NoteRaw],
    measure_starts: List[MeasureStart],
    tempo_map: List[TempoChange],
    palette_by_pitch: Dict[int, dict],
    out_path: Path,
    *,
    title: str = '',
    boundary_styles: Optional[List[Optional[str]]] = None,
    volta_texts: Optional[List[Optional[str]]] = None,
):
    q2s = quarters_to_seconds_factory(tempo_map)
    events = [(q2s(n.start_q), q2s(n.start_q + n.dur_q) - q2s(n.start_q), n.midi, n.voice, n) for n in notes]
    if not events:
        raise ValueError('No note events to render')
    start_min = min(t for t, *_ in events)
    end_max = max(t + d for t, d, *_ in events)

    left, right, bottom, top = MARGIN
    extra_top = MIX_HEIGHT + 6
    width_px  = int((end_max - start_min) * PX_PER_S + left + right)
    height_px = int(((ROWS_TOTAL) * Y_PER_LANE) + bottom + top + extra_top)

    plt.figure(figsize=(width_px/100, height_px/100), dpi=100)
    ax = plt.gca(); ax.set_facecolor(BG_COLOR)

    if SHOW_BAR_BEAT_GRID:
        draw_bar_beat_grid_with_numbers(
            ax=ax,
            q2s_func=q2s,
            measure_starts=measure_starts,
            start_min_s=start_min,
            px_per_s=PX_PER_S,
            height_px=height_px - extra_top,
            margin=(left, right, bottom, top + extra_top),
            boundary_styles=boundary_styles,
            volta_texts=volta_texts,
            bar_number_interval=BAR_NUMBER_INTERVAL,
            bar_number_dy_px=BAR_NUMBER_DY,
        )

    # 63-lane grid
    for lane in range(ROWS_TOTAL):
        y_line = bottom + lane * Y_PER_LANE
        is_octave_start = (lane % 7) == 0
        alpha = 0.22 if is_octave_start else 0.10
        lw    = 1.4  if is_octave_start else 1.0
        ax.add_line(plt.Line2D([left, width_px-right], [y_line, y_line], color=(1,1,1,alpha), linewidth=lw))
    for octv in range(OCT_MIN, OCT_MAX+1):
        lane_c = (octv - OCT_MIN) * 7
        y_label = bottom + lane_c * Y_PER_LANE + (Y_PER_LANE * 0.5)
        ax.text(left-8, y_label, f"C{octv}", color=(1,1,1,0.75), fontsize=9, ha='right', va='center')

    # Active-notes per-beat mix strip
    boundaries = build_beat_boundaries_seconds(measure_starts, q2s, start_min, end_max)
    y0 = height_px - (top + MIX_HEIGHT)
    h = MIX_HEIGHT

    def mix_oklch_for_interval(t0: float, t1: float) -> Optional[str]:
        w_sum = 0.0; L_acc=a_acc=b_acc=0.0
        for (ts, dur, midi, _voice, _n) in events:
            te = ts + dur
            overlap = max(0.0, min(t1, te) - max(t0, ts))
            if overlap <= 1e-9:
                continue
            row = palette_by_pitch.get(midi)
            if not row:
                pc = midi % 12
                cands = [p for p in palette_by_pitch if p % 12 == pc]
                if not cands:
                    continue
                mm = min(cands, key=lambda p: abs(p - midi))
                row = palette_by_pitch[mm]
            w = overlap * ALPHA
            L = row['_L']; C=row['_C']; H=row['_H']
            a = C*math.cos(math.radians(H)); b = C*math.sin(math.radians(H))
            L_acc += w*L; a_acc += w*a; b_acc += w*b; w_sum += w
        if w_sum == 0:
            return None
        L_avg = L_acc/w_sum; a_avg=a_acc/w_sum; b_avg=b_acc/w_sum
        C_avg = math.hypot(a_avg, b_avg)
        H_avg = (math.degrees(math.atan2(b_avg, a_avg)) + 360.0) % 360.0
        return oklch_to_hex(L_avg, C_avg, H_avg)

    for i in range(len(boundaries)-1):
        t0 = boundaries[i]; t1 = boundaries[i+1]
        hex_color = mix_oklch_for_interval(t0, t1)
        if hex_color is None: continue
        x = left + (t0 - start_min) * PX_PER_S
        w = max(1, (t1 - t0) * PX_PER_S)
        ax.add_patch(Rectangle((x, y0), w, h, facecolor=hex_color, edgecolor=(0,0,0,0), linewidth=0))

    # Notes (color by MIDI; lane by letter+octave)
    # optional: per-voice offsets scaled in lane units
    voices = sorted(set(v for *_, v, _n in events))
    v_index = {v:i for i, v in enumerate(voices)}
    v_offsets = {v: (i - (len(voices)-1)/2) * VOICE_OFFSET for v, i in v_index.items()}

    for t, d, m, v, n in events:
        row = palette_by_pitch.get(m)
        if not row:
            pc = m % 12
            cands = [p for p in palette_by_pitch if p % 12 == pc]
            if not cands: continue
            mm = min(cands, key=lambda p: abs(p - m))
            row = palette_by_pitch[mm]
        x = left + (t - start_min) * PX_PER_S
        w = max(1, d * PX_PER_S)
        li = lane_index(n.letter, n.octave)
        y = bottom + (li + v_offsets.get(v, 0.0)) * Y_PER_LANE
        hh = Y_PER_LANE * 0.78
        ax.add_patch(Rectangle((x, y), w, hh, facecolor=row['hex'], edgecolor=(0,0,0,0.45), linewidth=0.5, alpha=ALPHA))

    ax.set_xlim(0, width_px); ax.set_ylim(0, height_px)
    ax.set_xticks([]); ax.set_yticks([])
    if title:
        ax.text(left, height_px - top + 10, title, color='white', fontsize=12, va='bottom')
    for s in ax.spines.values(): s.set_visible(False)
    plt.tight_layout(pad=0.4)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=100, facecolor=ax.get_facecolor(), bbox_inches='tight')
    plt.close()

# ---------- Scale mix renderer (63 lanes) ----------
SHARP_ORDER = ['F','C','G','D','A','E','B']
FLAT_ORDER  = ['B','E','A','D','G','C','F']
LETTERS     = ['C','D','E','F','G','A','B']
BASE_OCT4   = {'C':60,'D':62,'E':64,'F':65,'G':67,'A':69,'B':71}

from typing import Tuple as _Tuple

def letter_map_from_fifths(fifths:int)->Dict[str,int]:
    m = {L:0 for L in LETTERS}
    if fifths>0:
        for i in range(min(7,fifths)):
            m[SHARP_ORDER[i]] = 1
    elif fifths<0:
        for i in range(min(7,-fifths)):
            m[FLAT_ORDER[i]] = -1
    return m

ACCIDENTAL_SYM = { -2: "𝄫", -1: "♭", 0: "", 1: "♯", 2: "𝄪" }

def collect_spelled_and_key_events_aligned(path_xml: Path) -> _Tuple[List[_Tuple[float,str,int]], List[KeyEvent]]:
    root = ET.parse(path_xml).getroot()
    letter_events: List[_Tuple[float,str,int]] = []
    key_events: List[KeyEvent] = []
    emitted_keys: Dict[float,int] = {}
    parts = root.findall('part')
    for part in parts:
        abs_qpos = 0.0
        divisions = 1.0
        for measure in part.findall('measure'):
            local_q = 0.0
            local_end_max = 0.0
            attr = measure.find('attributes')
            if attr is not None:
                key_el = attr.find('key')
                if key_el is not None:
                    f_txt = key_el.findtext('fifths')
                    if f_txt is not None:
                        try:
                            kv = int(f_txt)
                            tkey = abs_qpos
                            if tkey not in emitted_keys or emitted_keys[tkey] != kv:
                                key_events.append(KeyEvent(tkey, kv))
                                emitted_keys[tkey] = kv
                        except: pass
                div = attr.find('divisions')
                if div is not None:
                    try: divisions = float(div.text)
                    except: divisions = 1.0
            for el in list(measure):
                tag = el.tag
                if tag in ('attributes','sound','direction','barline'):
                    continue
                if tag=='forward':
                    local_q += float(el.findtext('duration','0'))/divisions; continue
                if tag=='backup':
                    local_q -= float(el.findtext('duration','0'))/divisions
                    if local_q < 0: local_q = 0.0
                    continue
                if tag!='note':
                    continue
                if el.find('rest') is not None:
                    local_q += float(el.findtext('duration','0'))/divisions
                    local_end_max = max(local_end_max, local_q)
                    continue
                chord = el.find('chord') is not None
                pitch = el.find('pitch')
                if pitch is None: continue
                step = pitch.findtext('step')
                alter_el = pitch.find('alter')
                alter = int(alter_el.text) if alter_el is not None else 0
                dur_q = float(el.findtext('duration','0'))/divisions
                start_local = local_q
                letter_events.append((abs_qpos + start_local, step, alter))
                if not chord:
                    local_q += dur_q
                local_end_max = max(local_end_max, start_local + dur_q)
            abs_qpos += local_end_max
    letter_events.sort(key=lambda x: x[0])
    key_events.sort(key=lambda k: k.at_quarters)
    if not key_events:
        key_events = [KeyEvent(0.0, 0)]
    return letter_events, key_events


def mix_color_from_letter_map(letter_map: Dict[str,int], palette_by_pitch: Dict[int,dict]) -> str:
    L_acc = a_acc = b_acc = 0.0
    count = 0
    for Ltr in LETTERS:
        midi = BASE_OCT4[Ltr] + letter_map[Ltr]
        row = palette_by_pitch.get(midi)
        if not row:
            pc = midi % 12
            cands = [p for p in palette_by_pitch if p % 12 == pc]
            if not cands: continue
            mm = min(cands, key=lambda p: abs(p - midi))
            row = palette_by_pitch[mm]
        L = row['_L']; C = row['_C']; H = row['_H']
        a = C * math.cos(math.radians(H)); b = C * math.sin(math.radians(H))
        L_acc += L; a_acc += a; b_acc += b
        count += 1
    if count == 0:
        return '#000000'
    L_avg = L_acc / count
    a_avg = a_acc / count
    b_avg = b_acc / count
    C_avg = math.hypot(a_avg, b_avg)
    H_avg = (math.degrees(math.atan2(b_avg, a_avg)) + 360.0) % 360.0
    return oklch_to_hex(L_avg, C_avg, H_avg)


def draw_scale_legend(ax, x_center: float, y_top: float, letter_map: Dict[str,int], palette_by_pitch: Dict[int,dict], *, swatch=14, gap=6, fontsize=8):
    letters = LETTERS
    total_w = 7*swatch + 6*gap
    x0 = x_center - total_w/2
    for i, Ltr in enumerate(letters):
        midi = BASE_OCT4[Ltr] + letter_map[Ltr]
        row = palette_by_pitch.get(midi)
        if not row:
            pc = midi % 12
            cands = [p for p in palette_by_pitch if p % 12 == pc]
            if cands:
                mm = min(cands, key=lambda p: abs(p - midi))
                row = palette_by_pitch[mm]
        hex_color = row['hex'] if row else '#444444'
        x = x0 + i*(swatch+gap)
        y = y_top - swatch
        ax.add_patch(Rectangle((x, y), swatch, swatch, facecolor=hex_color, edgecolor=(0,0,0,0.5), linewidth=0.6))
        alt = letter_map.get(Ltr, 0)
        sym = ACCIDENTAL_SYM.get(alt, "")
        label = f"{Ltr}{'♮' if alt == 0 else sym}"
        ax.text(x + swatch/2, y - 2, label, color=(1,1,1,0.9), fontsize=fontsize, ha='center', va='top')


def render_piano_roll_with_scale_mix(
    xml_path: Path,
    notes: List[NoteRaw],
    measure_starts: List[MeasureStart],
    tempo_map: List[TempoChange],
    palette_by_pitch: Dict[int, dict],
    out_path: Path,
    *,
    title: str = '',
    boundary_styles: Optional[List[Optional[str]]] = None,
    volta_texts: Optional[List[Optional[str]]] = None,
    explicit_key_events: Optional[List[Tuple[float,int]]] = None,
):
    q2s = quarters_to_seconds_factory(tempo_map)
    events = [(q2s(n.start_q), q2s(n.start_q + n.dur_q) - q2s(n.start_q), n.midi, n.voice, n) for n in notes]
    if not events:
        raise ValueError('No note events to render')
    start_min = min(t for t, *_ in events)
    end_max = max(t + d for t, d, *_ in events)

    left, right, bottom, top = MARGIN
    extra_top = MIX_HEIGHT + LEGEND_HEIGHT + 10
    width_px  = int((end_max - start_min) * PX_PER_S + left + right)
    height_px = int(((ROWS_TOTAL) * Y_PER_LANE) + bottom + top + extra_top)

    plt.figure(figsize=(width_px/100, height_px/100), dpi=100)
    ax = plt.gca(); ax.set_facecolor(BG_COLOR)

    if SHOW_BAR_BEAT_GRID:
        draw_bar_beat_grid_with_numbers(
            ax=ax,
            q2s_func=q2s,
            measure_starts=measure_starts,
            start_min_s=start_min,
            px_per_s=PX_PER_S,
            height_px=height_px - extra_top,
            margin=(left, right, bottom, top + extra_top),
            boundary_styles=boundary_styles,
            volta_texts=volta_texts,
            bar_number_interval=BAR_NUMBER_INTERVAL,
            bar_number_dy_px=BAR_NUMBER_DY,
        )

    # 63-lane grid
    for lane in range(ROWS_TOTAL):
        y_line = bottom + lane * Y_PER_LANE
        is_octave_start = (lane % 7) == 0
        alpha = 0.22 if is_octave_start else 0.10
        lw    = 1.4  if is_octave_start else 1.0
        ax.add_line(plt.Line2D([left, width_px-right], [y_line, y_line], color=(1,1,1,alpha), linewidth=lw))
    for octv in range(OCT_MIN, OCT_MAX+1):
        lane_c = (octv - OCT_MIN) * 7
        y_label = bottom + lane_c * Y_PER_LANE + (Y_PER_LANE * 0.5)
        ax.text(left-8, y_label, f"C{octv}", color=(1,1,1,0.75), fontsize=9, ha='right', va='center')

    # scale mix sources (score-order)
    letter_events_q, key_events_q = collect_spelled_and_key_events_aligned(xml_path)

    # legends ONLY at explicit key measures (timeline from parser)
    explicit_keys_q = explicit_key_events or []
    legend_times_q = [q for (q, _kv) in explicit_keys_q]

    # convert letter/key events to seconds (for strip color calculation)
    q2s_fn = quarters_to_seconds_factory(tempo_map)
    letter_events_s = [(q2s_fn(q), step, alt) for (q, step, alt) in letter_events_q]
    key_events_s = [KeyEvent(q2s_fn(ke.at_quarters), ke.fifths) for ke in key_events_q]

    def letter_map_at_seconds(t_sec: float) -> Dict[str,int]:
        if key_events_s:
            last_k = None
            for ke in key_events_s:
                if ke.at_quarters <= t_sec + 1e-9: last_k = ke.fifths
                else: break
            if last_k is None: last_k = key_events_s[0].fifths
            m = letter_map_from_fifths(last_k)
        else:
            m = letter_map_from_fifths(0)
        for ts, Ltr, alt in letter_events_s:
            if ts > t_sec + 1e-9: break
            m[Ltr] = alt
        return m

    # draw scale mix strip per beat
    boundaries_s = build_beat_boundaries_seconds(measure_starts, q2s, start_min, end_max)
    y_mix = height_px - (top + MIX_HEIGHT)
    for i in range(len(boundaries_s)-1):
        t0 = boundaries_s[i]; t1 = boundaries_s[i+1]
        cur_map = letter_map_at_seconds(t0)
        hex_color = mix_color_from_letter_map(cur_map, palette_by_pitch)
        x = left + (t0 - start_min) * PX_PER_S
        w = max(1, (t1 - t0) * PX_PER_S)
        ax.add_patch(Rectangle((x, y_mix), w, MIX_HEIGHT, facecolor=hex_color, edgecolor=(0,0,0,0), linewidth=0))

    # legends at explicit key measures
    y_legend_top = height_px - (top + MIX_HEIGHT + 6)
    for (tq, kv) in explicit_keys_q:
        t_sec = q2s_fn(tq)
        if t_sec < start_min - 1e-6 or t_sec > end_max + 1e-6: continue
        x_center = left + (t_sec - start_min) * PX_PER_S
        cur_map = letter_map_from_fifths(kv)
        draw_scale_legend(ax, x_center, y_legend_top, cur_map, palette_by_pitch, swatch=12, gap=5, fontsize=8)

    # notes
    voices = sorted(set(v for *_, v, _n in events))
    v_index = {v:i for i, v in enumerate(voices)}
    v_offsets = {v: (i - (len(voices)-1)/2) * VOICE_OFFSET for v, i in v_index.items()}

    for t, d, m, v, n in events:
        row = palette_by_pitch.get(m)
        if not row:
            pc = m % 12
            cands = [p for p in palette_by_pitch if p % 12 == pc]
            if not cands: continue
            mm = min(cands, key=lambda p: abs(p - m))
            row = palette_by_pitch[mm]
        x = left + (t - start_min) * PX_PER_S
        w = max(1, d * PX_PER_S)
        li = lane_index(n.letter, n.octave)
        y = bottom + (li + v_offsets.get(v, 0.0)) * Y_PER_LANE
        hh = Y_PER_LANE * 0.78
        ax.add_patch(Rectangle((x, y), w, hh, facecolor=row['hex'], edgecolor=(0,0,0,0.45), linewidth=0.5, alpha=ALPHA))

    ax.set_xlim(0, width_px); ax.set_ylim(0, height_px)
    ax.set_xticks([]); ax.set_yticks([])
    if title:
        ax.text(left, height_px - top + 10, title, color='white', fontsize=12, va='bottom')
    for s in ax.spines.values(): s.set_visible(False)
    plt.tight_layout(pad=0.4)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=100, facecolor=ax.get_facecolor(), bbox_inches='tight')
    plt.close()

# ---------- CLI ----------

def main():
    ap = argparse.ArgumentParser(description='Render a color piano roll (v2.5 score-accurate, 63-lane diatonic+octave).')
    ap.add_argument('musicxml', type=Path, help='Input MusicXML (.musicxml or .xml)')
    ap.add_argument('palette', type=Path, help='Palette JSON (pitch-color-mapping.json)')
    ap.add_argument('--mix', choices=['active','scale'], default='active', help='Harmony strip mode')
    ap.add_argument('-o','--out', type=Path, default=Path('piano-roll.png'), help='Output image (.png or .svg)')
    args = ap.parse_args()

    palette_by_pitch = build_palette_lookup(args.palette)
    notes_raw, measure_starts, tempo_map, boundary_styles, volta_texts, explicit_key_events = parse_musicxml(args.musicxml)
    notes_merged = merge_tied_notes(notes_raw)

    if args.mix == 'scale':
        render_piano_roll_with_scale_mix(
            xml_path=args.musicxml,
            notes=notes_merged,
            measure_starts=measure_starts,
            tempo_map=tempo_map,
            palette_by_pitch=palette_by_pitch,
            out_path=args.out,
            title=args.musicxml.stem,
            boundary_styles=boundary_styles,
            volta_texts=volta_texts,
            explicit_key_events=explicit_key_events,
        )
    else:
        render_piano_roll(
            notes=notes_merged,
            measure_starts=measure_starts,
            tempo_map=tempo_map,
            palette_by_pitch=palette_by_pitch,
            out_path=args.out,
            title=args.musicxml.stem,
            boundary_styles=boundary_styles,
            volta_texts=volta_texts,
        )

if __name__ == '__main__':
    main()
