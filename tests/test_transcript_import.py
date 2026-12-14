import tempfile
import unittest
import zipfile
from pathlib import Path

from src.transcript_import import parse_transcript, word_text


class TranscriptImportTest(unittest.TestCase):
    def test_docx_teams_runs_and_tabs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "meeting.docx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", """
                    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                      <w:body>
                        <w:p><w:r><w:t>Alex started transcription</w:t></w:r></w:p>
                        <w:p><w:r><w:t>Alex</w:t><w:tab/><w:t>0:03</w:t></w:r></w:p>
                        <w:p><w:r><w:t>Good </w:t></w:r><w:r><w:t>morning.</w:t></w:r></w:p>
                        <w:p><w:r><w:t>Sam  1:03:12</w:t><w:br/><w:t>Hello!</w:t></w:r></w:p>
                      </w:body>
                    </w:document>""")
            body, names, duration, labelled = parse_transcript(word_text(path), "docx")
            self.assertEqual(body, "[0:03] [Alex] Good morning.\n[1:03:12] [Sam] Hello!")
            self.assertEqual(names, ["Alex", "Sam"])
            self.assertEqual(duration, 3792)
            self.assertTrue(labelled)

    def test_srt_mixed_cues(self):
        body, names, duration, _ = parse_transcript(
            "1\r\n00:00:00,400 --> 00:00:02,000\r\nMia: One\r\nline\r\n\r\n"
            "2\r\n00:00:02,100 --> 00:00:04,500\r\nAnother", "srt")
        self.assertEqual(body, "[00:00:00.400] [Mia] One line\n[00:00:02.100] Another")
        self.assertEqual(names, ["Mia"])
        self.assertEqual(duration, 4.5)

    def test_steno_export_uses_only_timed_copy(self):
        body, names, _, _ = parse_transcript(
            "# Meeting\n## Transcript\nMe: Hi\n## Timestamped transcript\n[00:01] [You] Hi",
            "md", "Alex")
        self.assertEqual(body, "[00:01] [Alex] Hi")
        self.assertEqual(names, ["Alex"])

    def test_unidentified_colleague_is_not_the_local_user(self):
        self.assertEqual(parse_transcript("Me: Hello", "txt")[:2], ("[Recorder] Hello", []))
        self.assertEqual(parse_transcript("Plain text.", "txt")[:2], ("Plain text.", []))

    def test_empty_or_invalid_captions(self):
        for text in ("", "WEBVTT\n\n", "invalid"):
            with self.assertRaises(ValueError):
                parse_transcript(text, "vtt")

    def test_agenda_range_does_not_discard_surrounding_conversation(self):
        text = "Sam: Hello\nLee: I can start at noon.\n\n12:00 --> 13:00\nLunch\n\nSam: Good."
        body, names, _, _ = parse_transcript(text, "txt")
        self.assertIn("[Sam] Hello", body)
        self.assertIn("[Sam] Good.", body)
        self.assertEqual(names, ["Sam", "Lee"])

    def test_multiple_voices_share_one_cue(self):
        text = "WEBVTT\n\n00:01.000 --> 00:04.000\n<v Sam>Hi.</v>\n<v Lee>Hi Sam.</v>"
        body, names, _, _ = parse_transcript(text, "vtt")
        self.assertEqual(body, "[00:01.000] [Sam] Hi.\n[00:01.000] [Lee] Hi Sam.")
        self.assertEqual(names, ["Sam", "Lee"])
