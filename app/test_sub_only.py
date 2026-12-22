import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subtitle_engine as se


class SubtitleTimelineTests(unittest.TestCase):
    def test_delayed_audio_and_final_cue_stay_on_video_timeline(self):
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / 'delayed.mp4'
            source.touch()
            cfg = dict(src='en', dst=None, formats={'srt'}, max_chars=42,
                       max_lines=2, max_dur=7, outdir=d, voice=False)
            result = dict(language='en', segments=[
                dict(start=0.5, end=1.5, text='First sentence.'),
                dict(start=3.8, end=4, text='Last sentence.')])
            engine = se.Engine()
            with patch.object(engine, 'transcribe', return_value=(result, 4)), \
                 patch('timeline_audio.media_timing', return_value=(6, 2)):
                info = engine.process(str(source), cfg, lambda p: None)
            text = Path(info['files'][0]).read_text(encoding='utf-8')
            self.assertIn('00:00:02,500 --> 00:00:03,700', text)
            self.assertIn('00:00:05,800 --> 00:00:06,000', text)

    def test_overlaps_and_zero_length_keep_all_text_in_bounds(self):
        from timeline_audio import normalize_cues
        cues = [dict(start=0, end=1, text='One'),
                dict(start=0, end=0, text='two'),
                dict(start=0.9, end=2, text='three'),
                dict(start=2, end=2, text='four')]
        cues = normalize_cues(cues, 2)
        cues = normalize_cues(se.polish_timing(cues), 2, min_duration=.001)
        self.assertEqual(' '.join(c['text'] for c in cues), 'One two three four')
        self.assertTrue(all(0 <= c['start'] < c['end'] <= 2 for c in cues))
        self.assertTrue(all(a['end'] <= b['start'] for a,b in zip(cues,cues[1:])))


class LanguageTests(unittest.TestCase):
    def test_both_lists_sorted_and_letter_cycles(self):
        import wx
        import whisper_autosub as gui
        app = wx.App.Get() or wx.App(False)
        with patch.object(gui.MainFrame, 'check_updates', return_value=None):
            frame = gui.MainFrame()
        class Key:
            def __init__(self, letter): self.letter = letter
            def GetUnicodeKey(self): return ord(self.letter)
            def ControlDown(self): return False
            def AltDown(self): return False
            def Skip(self): pass
        try:
            for control in (frame.cb_src, frame.cb_dst):
                names = list(control.GetItems())[1:]
                self.assertEqual(names, sorted(names, key=str.casefold))
                control.SetSelection(0)
                control.on_initial(Key('v'))
                self.assertEqual(control.GetValue(), 'Vietnamese')
                control.SetSelection(0)
                for name in ('Catalan', 'Chinese', 'Croatian', 'Czech', 'Catalan'):
                    control.on_initial(Key('c'))
                    self.assertEqual(control.GetValue(), name)
            self.assertFalse(frame.read_cfg()['voice'])
        finally:
            frame.Destroy()
            app.ProcessPendingEvents()


if __name__ == '__main__': unittest.main()
