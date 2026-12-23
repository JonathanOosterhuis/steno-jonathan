"""Conservative, display-only detection of call audio leaking into the mic."""

import subprocess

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
    mic -= mic.mean()
    call -= call.mean()
    # Normalize at each lag so louder playback doesn't bias the comparison.
    energy = np.r_[0, np.cumsum(call ** 2)]
    norm = np.sqrt((mic @ mic) * (energy[len(mic):] - energy[:-len(mic)]))
    similarity = abs(np.correlate(call, mic, "valid")) / np.maximum(norm, 1)
    return bool(similarity.max() >= _MIN_CORRELATION)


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
