"""Acoustic detection of call audio leaking into the mic."""

import logging
import math
import re
import subprocess
import wave
from difflib import SequenceMatcher

logger = logging.getLogger(__name__)

_RATE = 4000
_WINDOW = 0.6
_MARGIN = 0.2
_MIN_OVERLAP = 0.8
_MIN_CORRELATION = 0.27
_MAX_SAMPLES = 9


def _intervals(segments):
    result = []
    for start, end in sorted((s["start"], s["end"]) for s in segments):
        if end <= start:
            continue
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def _matching_audio(ffmpeg, recording, midpoint):
    import numpy as np

    # Select channels explicitly so a mono file cannot become dual mono.
    data = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-ss", str(midpoint - 0.5),
         "-t", "1", "-i", str(recording), "-vn", "-af",
         "pan=stereo|c0=c0|c1=c1", "-ar", str(_RATE), "-f", "s16le", "-"],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3,
    ).stdout
    if len(data) < _RATE * 4 * 0.95:
        return False
    stereo = np.frombuffer(data, dtype="<i2").reshape(-1, 2).astype(float)
    margin = round(_RATE * _MARGIN)
    mic = stereo[margin:-margin, 0]
    call = stereo[:, 1]
    return _correlation(mic, call) >= _MIN_CORRELATION


def _correlation(mic, call):
    import numpy as np

    mic = mic - mic.mean()
    call = call - call.mean()
    # Normalize at each lag so louder playback doesn't bias the comparison.
    energy = np.r_[0, np.cumsum(call ** 2)]
    norm = np.sqrt((mic @ mic) * (energy[len(mic):] - energy[:-len(mic)]))
    similarity = abs(np.correlate(call, mic, "valid")) / np.maximum(norm, 1)
    return float(similarity.max())


def likely_mic_echo(recording, mic_segments, system_segments, offset=0):
    """Require both sustained overlap and repeated matches in the stereo file."""
    if not recording:
        return False
    mic = _intervals(mic_segments)
    call = _intervals(system_segments)
    duration = sum(end - start for start, end in mic)
    if duration < 5 or not call:
        return False
    overlap = 0
    points = []
    i = 0
    for start, end in mic:
        while i < len(call) and call[i][1] <= start:
            i += 1
        j = i
        while j < len(call) and call[j][0] < end:
            left, right = max(start, call[j][0]), min(end, call[j][1])
            overlap += right - left
            midpoint = (left + right) / 2 - offset
            if right - left >= _WINDOW and midpoint >= 0.5:
                points.append(midpoint)
            j += 1
    if overlap < _MIN_OVERLAP * duration or len(points) < 5:
        return False

    from src.transcriber import _resolve_ffmpeg

    try:
        ffmpeg = _resolve_ffmpeg()
        if not ffmpeg:
            return False
        count = min(len(points), _MAX_SAMPLES)
        required = (2 * count + 2) // 3
        hits = 0
        for index in range(count):
            point = points[int((index + 0.5) * len(points) / count)]
            hits += _matching_audio(ffmpeg, recording, point)
            if hits >= required:
                return True
            if hits + count - index - 1 < required:
                return False
    except (OSError, subprocess.SubprocessError, ValueError):
        # A missing decoder or damaged recording must never hide a speaker.
        return False
    return False


def _read_window(channel, start, end):
    import numpy as np

    # Split WAVs are mono 16 kHz PCM. Average four samples per bin to
    # compare at the same rate as the speaker review clips.
    channel.setpos(start * 4)
    data = channel.readframes((end - start) * 4)
    if len(data) != (end - start) * 8:
        raise EOFError
    return np.frombuffer(data, dtype="<i2").reshape(-1, 4).mean(axis=1)


def _window_scores(mic, call, start, end):
    """Check the whole utterance so one matching phrase cannot erase a reply."""
    import numpy as np

    left = round(start * _RATE)
    right = round(end * _RATE)
    margin = round(_MARGIN * _RATE)
    scores = []
    width = min(right - left, round(_WINDOW * _RATE))
    count = (right - left + width - 1) // width
    for i in range(count):
        a = left + (right - left - width) * i // max(1, count - 1)
        b = a + width
        local = _read_window(mic, a, b)
        remote = _read_window(call, max(0, a - margin),
                              min(call.getnframes() // 4, b + margin))
        if len(remote) < len(local):
            raise EOFError
        scores.append((_correlation(local, remote), float(np.mean(local ** 2))))
    return scores


def _is_duplicate(mic, call, segment, references):
    start, end = segment["start"], segment["end"]
    if start < 0 or end > mic.getnframes() / mic.getframerate() or not 0.18 <= end - start <= 60:
        return False
    nearby = [s for s in references if s["end"] > start and s["start"] < end]
    if not nearby:
        return False
    words = _words(segment["text"])
    other = _words(" ".join(s["text"] for s in nearby))
    if not words or not other:
        return False
    support = _support(words, other)
    # No acoustic score alone proves the remote transcript contains the
    # local words. Require time and text coverage, especially for short replies.
    padded = ({"start": s["start"] - _MARGIN, "end": s["end"] + _MARGIN} for s in nearby)
    coverage = sum(min(end, b) - max(start, a) for a, b in _intervals(padded))
    if coverage < 0.7 * (end - start) or support < 0.3:
        return False
    if len(words) <= 4 and support < 2 / 3:
        return False
    threshold = _MIN_CORRELATION if support >= 0.5 else 0.4
    return _matches_windows(mic, call, start, end, threshold)


def _words(text):
    return re.findall(r"\w+(?:['’]\w+)*", text.casefold())


def _support(words, other):
    blocks = SequenceMatcher(None, words, other, autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks) / len(words)


def _matches_windows(mic, call, start, end, threshold):
    scores = _window_scores(mic, call, start, end)
    peak = max(power for _, power in scores)
    active = [score for score, power in scores if power >= peak * 0.03]
    if not active or min(active) < 0.18:
        return False
    return sum(active) / len(active) >= threshold


def remove_transcript_echoes(mic_segments, system_segments, mic_path, system_path):
    """Keep the original call text. Never remove a speaker or a full channel by identity."""
    def timed(s):
        return (s.get("has_timestamps", True) and s.get("text")
                and s.get("start") is not None and s.get("end") is not None
                and math.isfinite(s["start"]) and math.isfinite(s["end"])
                and s["end"] > s["start"])

    if not mic_segments or not system_segments or not mic_path or not system_path:
        return mic_segments
    try:
        references = [s for s in system_segments if timed(s)]
        with wave.open(str(mic_path), "rb") as mic, wave.open(str(system_path), "rb") as call:
            if any(w.getparams()[:3] != (1, 2, 16000) for w in (mic, call)):
                return mic_segments
            kept = [s for s in mic_segments if not timed(s)
                    or not _is_duplicate(mic, call, s, references)]
    except (OSError, EOFError, wave.Error, ValueError, TypeError):
        logger.warning("Skipping acoustic echo check for unavailable audio or timing")
        return mic_segments
    logger.info("Acoustic echo check removed %d/%d mic segments", len(mic_segments) - len(kept), len(mic_segments))
    return kept


def remove_turn_echoes(tagged, mic_path, system_path):
    """After diarization, parts of a mixed ASR sentence can be checked separately.

    Turns only carry a start. Compare the onset with the call and require the
    words to already occur nearby. Never infer that a whole cluster is an echo.
    """
    if not mic_path or not system_path:
        return tagged
    references = [(start, _words(text)) for start, _, text, channel, _, timed in tagged
                  if channel == "system" and timed]
    if not references:
        return tagged
    kept = []
    try:
        with wave.open(str(mic_path), "rb") as mic, wave.open(str(system_path), "rb") as call:
            if any(w.getparams()[:3] != (1, 2, 16000) for w in (mic, call)):
                return tagged
            for turn in tagged:
                start, _, text, channel, _, timed = turn
                if channel != "mic" or not timed or not math.isfinite(start) or start < 0:
                    kept.append(turn)
                    continue
                words = _words(text)
                nearby = [token for time, tokens in references
                          if abs(time - start) <= 1.5 for token in tokens]
                if not words or not nearby or _support(words, nearby) < 1.0:
                    kept.append(turn)
                    continue
                end = min(start + min(2, 0.32 * len(words)), mic.getnframes() / 16000)
                if end - start < 0.18 or not _matches_windows(mic, call, start, end, _MIN_CORRELATION):
                    kept.append(turn)
    except (OSError, EOFError, wave.Error, ValueError, TypeError):
        return tagged
    return kept
