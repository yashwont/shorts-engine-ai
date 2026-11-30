"""Burned-in captions: transcript segments -> an ASS subtitle file.

The transcript only has segment-level timestamps, so per-word timing is
estimated by spreading each segment's duration over its words in proportion to
their length. That is accurate enough for short phrases to look in sync.

Styles:
  pop      big uppercase text, a few words at a time, current word highlighted
  classic  white text with a dark outline, short phrases
  minimal  smaller, quieter phrases
"""
import math
import re
from typing import Dict, List, Optional, Tuple

STYLES = ("pop", "classic", "minimal")

# (max words per phrase, max chars per phrase)
_PHRASE_LIMITS = {"pop": (3, 22), "classic": (6, 38), "minimal": (8, 48)}
_BREAK_AFTER = re.compile(r"[.!?…,;:]$")

Word = Tuple[float, float, str]  # start, end (clip-relative seconds), text


def _clip_words(segments: List[Dict], clip_start: float, clip_end: float) -> List[List[Word]]:
    """Words per segment that fall inside the clip, with clip-relative times."""
    out: List[List[Word]] = []
    for seg in segments:
        text = (seg.get("text") or "").strip()
        s, e = float(seg["start"]), float(seg["end"])
        if not math.isfinite(s) or not math.isfinite(e):
            continue
        if not text or e <= clip_start or s >= clip_end or e <= s:
            continue
        tokens = text.split()
        weights = [len(t) + 1 for t in tokens]
        total = float(sum(weights))
        t0 = s
        words: List[Word] = []
        for tok, w in zip(tokens, weights):
            t1 = t0 + (e - s) * (w / total)
            if t1 > clip_start and t0 < clip_end:
                a = max(t0, clip_start) - clip_start
                b = min(t1, clip_end) - clip_start
                if b > a:
                    words.append((a, b, tok))
            t0 = t1
        if words:
            out.append(words)
    return out


def _phrases(words: List[Word], style: str) -> List[List[Word]]:
    max_words, max_chars = _PHRASE_LIMITS[style]
    phrases: List[List[Word]] = []
    cur: List[Word] = []
    chars = 0
    for w in words:
        if cur and (len(cur) >= max_words or chars + len(w[2]) + 1 > max_chars):
            phrases.append(cur)
            cur, chars = [], 0
        cur.append(w)
        chars += len(w[2]) + 1
        if _BREAK_AFTER.search(w[2]):
            phrases.append(cur)
            cur, chars = [], 0
    if cur:
        phrases.append(cur)
    return phrases


def _esc(text: str) -> str:
    """Make text safe inside an ASS dialogue line."""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    return text.replace("\\", "").replace("{", "(").replace("}", ")")


def _t(sec: float) -> str:
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    return f"{cs // 360000}:{(cs // 6000) % 60:02d}:{(cs // 100) % 60:02d}.{cs % 100:02d}"


def _style_line(style: str, out_w: int, out_h: int) -> str:
    short = min(out_w, out_h)
    # name, font size, outline, shadow, margin from bottom (fraction of height), bold
    spec = {
        "pop":     (round(short * 0.078), round(short * 0.012), 2, 0.22, 1),
        "classic": (round(short * 0.056), round(short * 0.007), 1, 0.12, 1),
        "minimal": (round(short * 0.042), round(short * 0.004), 0, 0.08, 0),
    }[style]
    size, outline, shadow, margin_v, bold = spec
    side = round(out_w * 0.06)
    # Format: Name,Font,Size,Primary,Secondary,Outline,Back,Bold,Italic,Underline,
    #   Strike,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,
    #   MarginL,MarginR,MarginV,Encoding
    return (
        f"Style: Cap,Arial,{size},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        f"{-bold},0,0,0,100,100,0,0,1,{outline},{shadow},2,{side},{side},"
        f"{round(out_h * margin_v)},1"
    )


def build_ass(
    segments: List[Dict],
    clip_start: float,
    clip_end: float,
    out_w: int,
    out_h: int,
    style: str,
) -> Optional[str]:
    """Return ASS subtitle text for one clip, or None if it has no speech."""
    if style not in STYLES:
        return None
    seg_words = _clip_words(segments, clip_start, clip_end)
    if not seg_words:
        return None

    events: List[str] = []
    for words in seg_words:
        phrases = _phrases(words, style)
        for pi, phrase in enumerate(phrases):
            p_start = phrase[0][0]
            p_end = phrase[-1][1]
            # Hold the last phrase of a run a touch longer, never into the next one.
            nxt = phrases[pi + 1][0][0] if pi + 1 < len(phrases) else None
            if nxt is not None:
                p_end = max(p_end, min(nxt, p_end + 0.25))
            if style == "pop":
                texts = [_esc(w[2]).upper() for w in phrase]
                for wi, (ws, we, _) in enumerate(phrase):
                    end = phrase[wi + 1][0] if wi + 1 < len(phrase) else p_end
                    shown = " ".join(
                        ("{\\c&H00E5FF&}" + t + "{\\c&HFFFFFF&}") if i == wi else t
                        for i, t in enumerate(texts)
                    )
                    events.append(f"Dialogue: 0,{_t(ws)},{_t(end)},Cap,,0,0,0,,{shown}")
            else:
                text = " ".join(_esc(w[2]) for w in phrase)
                events.append(f"Dialogue: 0,{_t(p_start)},{_t(p_end)},Cap,,0,0,0,,{text}")

    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {out_w}\nPlayResY: {out_h}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,"
        "Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,"
        "Alignment,MarginL,MarginR,MarginV,Encoding\n"
        f"{_style_line(style, out_w, out_h)}\n\n"
        "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n"
    )
    return header + "\n".join(events) + "\n"
