import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import subtitle_engine as se


class RegressionTests(unittest.TestCase):
    def test_real_audio_decoder(self):
        from faster_whisper.audio import decode_audio
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "âm thanh.wav")
            with wave.open(path, "wb") as w:
                w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                w.writeframes(b"\0\0" * 16000)
            self.assertEqual(len(decode_audio(path)), 16000)

    def test_skip_requires_all_requested_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = dict(src="pt", dst="vi", formats={"srt", "vtt"}, outdir=d,
                       skip_existing=True)
            eng = se.Engine()
            Path(d, "clip.mp4").touch()
            Path(d, "clip.pt.srt").write_text("existing")
            with patch.object(eng, "transcribe", side_effect=RuntimeError("ASR called")):
                with self.assertRaisesRegex(RuntimeError, "ASR called"):
                    eng.process(str(Path(d, "clip.mp4")), cfg, lambda p: None)
                for lang in ("pt", "vi"):
                    for fmt in ("srt", "vtt"):
                        Path(d, "clip.%s.%s" % (lang, fmt)).write_text("existing")
                self.assertEqual(eng.process(str(Path(d, "clip.mp4")), cfg, lambda p: None)["files"], [])

    def test_cancel_before_inference(self):
        eng = se.Engine()
        eng.cancel.set()
        with self.assertRaises(se.Cancelled):
            eng.transcribe("missing.wav", "pt", "", lambda p: None)

    def test_subtitle_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            cues = [{"start": 0.5, "end": 2.5, "text": "Xin chào bạn."}]
            paths = se.write_outputs(str(Path(d, "clip.vi")), cues, {"srt", "vtt", "txt"}, 42)
            self.assertEqual(len(paths), 3)
            self.assertIn("00:00:00,500 --> 00:00:02,500", Path(d, "clip.vi.srt").read_text(encoding="utf-8"))
            self.assertTrue(Path(d, "clip.vi.vtt").read_text(encoding="utf-8").startswith("WEBVTT"))

    def test_batch_files_use_crlf(self):
        # cmd.exe có thể bỏ qua nhãn nếu tệp chỉ dùng LF.
        for p in Path(__file__).resolve().parents[1].glob("*.bat"):
            data = p.read_bytes()
            self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), p.name)


if __name__ == "__main__":
    unittest.main()
