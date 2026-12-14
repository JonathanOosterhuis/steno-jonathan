"""Read external meeting transcripts without opening audio or changing voice profiles."""
import html
import re
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

MAX_BYTES = 10 * 1024 * 1024
TIME = r"\d{1,3}:[0-5]\d(?::[0-5]\d)?(?:[.,]\d{1,3})?"
CUE = re.compile(rf"^({TIME})\s+-->\s+({TIME})")
HEADER = re.compile(rf"^(.{{1,100}}?)\s+({TIME})$")
LABEL = re.compile(r"^(?:\[([^\]\n]{1,100})\]|\*{0,2}([\w][\w .’'(),/-]{0,80}?)\*{0,2}:)(?:\*\*)?\s+(.+)$")
STAMP = re.compile(rf"^\[?({TIME})\]?\s+(.+)$")
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def word_text(path):
    with zipfile.ZipFile(path) as archive:
        entry = archive.getinfo("word/document.xml")
        if entry.file_size > MAX_BYTES:
            raise ValueError("Document too large")
        xml = archive.read(entry).decode("utf-8-sig")
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("Unsupported XML")
    root = ElementTree.fromstring(xml)
    paragraphs = []
    for paragraph in root.iter(WORD + "p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == WORD + "t":
                parts.append(node.text or "")
            elif node.tag in (WORD + "br", WORD + "cr", WORD + "tab"):
                parts.append("\t" if node.tag == WORD + "tab" else "\n")
        paragraphs.append("".join(parts))
    text = "\n".join(paragraphs)
    # Teams includes a title, recording date and transcription notices outside the speech.
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if HEADER.fullmatch(line.strip())), None)
    if first is not None and re.search(
        r"started transcription|started the transcription|transcriptie gestart|meeting transcript",
        "\n".join(lines[:first]), re.I,
    ):
        lines = lines[first:]
    return "\n".join(line for line in lines if not re.search(
        r"(?:stopped transcription|stopped the transcription|transcriptie gestopt)\s*$", line, re.I
    ))


def seconds(stamp):
    total = 0
    for part in stamp.replace(",", ".").split(":"):
        total = total * 60 + float(part)
    return total


def subtitle_turns(text):
    for block in re.split(r"\n[ \t]*\n+", text):
        lines = block.strip().splitlines()
        if not lines or lines[0].startswith(("NOTE ", "NOTE\t", "STYLE", "REGION")):
            continue
        index = 0 if CUE.match(lines[0]) else 1
        if index >= len(lines):
            continue
        cue = CUE.match(lines[index])
        if not cue:
            continue
        body = " ".join(lines[index + 1:]).strip()
        # WebVTT permits multiple voice spans in a single cue.
        parts = re.split(r"<v(?:\.[^ >]+)*\s+([^>]+)>", body)
        for i in range(0, len(parts), 2):
            name = html.unescape(parts[i - 1]) if i else None
            speech = html.unescape(re.sub(r"<[^<>]*>", "", parts[i])).strip()
            if not name and (label := LABEL.match(speech)):
                name, speech = label[1] or label[2], label[3]
            if speech:
                yield cue[1], name, speech, seconds(cue[2])


def text_turns(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # Teams Word exports place each speaker and offset above the utterance.
    pending = None
    for line in lines:
        if not pending and (header := HEADER.fullmatch(line)) and ":" not in header[1] and not line.startswith("["):
            pending = (header[2], header[1])
            continue
        if pending:
            yield pending[0], pending[1], line, seconds(pending[0])
            pending = None
            continue
        stamp = None
        if match := STAMP.match(line):
            stamp, line = match.groups()
        name = None
        if label := LABEL.match(line):
            name, line = label[1] or label[2], label[3]
        yield stamp, name, line, seconds(stamp) if stamp else 0
    if pending:
        yield None, None, " ".join(reversed(pending)), 0


def parse_transcript(text, extension, author=""):
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\ufeff \t\n")
    if "\x00" in text or len(text.encode()) > MAX_BYTES:
        raise ValueError("Invalid text")
    # A time range in the middle of prose can be an agenda item.
    first_lines = text.split("\n", 2)
    starts_with_cue = CUE.match(first_lines[0]) or (
        first_lines[0].isdigit() and len(first_lines) > 1 and CUE.match(first_lines[1])
    )
    if extension in ("vtt", "srt") or text.startswith("WEBVTT") or starts_with_cue:
        turns = subtitle_turns(text)
    else:
        section = re.search(r"^## Timestamped transcript[ \t]*$", text, re.M) or re.search(r"^## Transcript[ \t]*$", text, re.M)
        if section:
            text = text[section.end():].split("\n## ", 1)[0].strip()
        turns = text_turns(text)
    names = {}
    duration = 0
    lines = []
    labelled = False
    for stamp, name, body, end in turns:
        duration = max(duration, end)
        prefix = f"[{stamp.replace(',', '.')}]" if stamp else ""
        if name:
            name = re.sub(r"[\[\]\r\n]", "", name).strip()
            if len(name) > 100:
                raise ValueError("Invalid speaker label")
            if name.casefold() in ("you", "me", "ik", "jij"):
                name = author or "Recorder"
            if name and not re.fullmatch(r"(?:others|speaker \d+|unknown|recorder)", name, re.I):
                names.setdefault(name.casefold(), name)
            labelled = True
            prefix = f"{prefix} [{name}]".strip()
        lines.append(f"{prefix} {body}".strip())
    if not lines:
        raise ValueError("Empty transcript")
    return "\n".join(lines), list(names.values()), duration, labelled


def import_transcript(path: Path, output: Path, author: str, started: str):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("File too large")
    extension = path.suffix[1:].lower()
    if extension == "docx":
        text = word_text(path)
    else:
        data = path.read_bytes()
        text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    body, names, duration, labelled = parse_transcript(text, extension, author)
    from src.config import get_config, _atomic_write_json
    from src.word_corrections import correct_transcript
    body = correct_transcript(body, get_config().get_word_corrections(), diarised=labelled)
    date = datetime.fromisoformat(started) if started else datetime.now()
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"import_{uuid.uuid4().hex}_summary.json"
    meeting = {
        "session_info": {
            "name": f"Conversation - {date:%d %b, %H:%M}", "summary_file": str(target), "processed_at": date.isoformat(),
            "duration_seconds": duration, "duration_minutes": round(duration / 60, 2),
            "notes_generated": False, "imported_transcript": True,
        },
        "transcript": body, "is_diarised": labelled, "participants": names,
        "summary": "", "user_notes": "", "folders": [], "discussion_areas": [],
        "key_points": [], "action_items": [],
    }
    _atomic_write_json(target, meeting)
    return target
