import json
import logging
import os
import sys
import unittest
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
import wx
import whisper_autosub as gui

def wait_until(app, check, timeout=6):
    limit = time.monotonic() + timeout
    while True:
        app.Yield()
        if check():
            break
        if time.monotonic() > limit:
            raise AssertionError("timed out")
        time.sleep(.01)

class MultiTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = wx.App.Get() or wx.App(False)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.paths = [str(cls.dir/("Tập %d.wav"%n)) for n in range(1,6)]
        for path in cls.paths:
            Path(path).touch()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        cfg = self.dir / (self._testMethodName + ".json")
        self.settings = cfg
        patches = [patch.object(gui, 'SETTINGS_PATH', str(cfg)),patch.object(wx, 'MessageBox', return_value=wx.YES),patch.object(gui,'run_isolated',self.worker)]
        self.choices = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        self.box = self.choices[1]
        self.started=[]
        self.gates={p:threading.Event() for p in self.paths}
        self.frame=gui.MainFrame(show=False)
        self.frame.Layout()

    def worker(self, path, cfg, cancel, cb, log):
        self.started.append((path, cfg))
        log("log " + path)
        cb(44.5)
        while not self.gates[path].wait(.01):
            if cancel.is_set(): raise gui.se.Cancelled()
        if cancel.is_set(): raise gui.se.Cancelled()
        cb(100)
        return dict(files=['mock.srt'],audio=8,total=2)

    def wait(self, check):
        wait_until(self.app,check)

    def tearDown(self):
        for gate in self.gates.values():
            gate.set()
        if self.frame:
            self.wait(lambda: not self.frame or not self.frame.active)
        if self.frame:
            self.frame.destroy_frame()
        self.app.Yield()

    def test_tabs_and_formats(self):
        f=self.frame
        f.current.tx_prompt.SetValue('Test 1')
        with patch.object(gui,'choose_files',return_value=self.paths[:3]):
            f.on_split(None)
        a,b,c=f.tabs()
        self.assertEqual(f.current,a)
        self.assertEqual([t.paths()[0] for t in f.tabs()],self.paths[:3])
        self.assertEqual(b.tx_prompt.GetValue(),'Test 1')
        b.tx_prompt.SetValue('Test 2')
        b.ck_txt.SetValue(True)
        b.ck_srt.SetValue(False)
        self.assertEqual(a.read_cfg()['formats'],{'srt'})
        self.assertEqual(b.read_cfg()['formats'],{'txt'})
        f.on_run_all(None)
        self.wait(lambda: a.gauge.GetValue() == 440 and b.gauge.GetValue() == 440)
        self.assertEqual((len(f.active),len(f.pending)),(2,1))
        self.assertTrue('44%' in f.book.GetPageText(0))
        self.assertFalse(a.cb_dst.IsEnabled())
        self.assertEqual(c.state,'queued')
        self.assertEqual(self.started[1][1]['formats'],{'txt'})
        self.assertNotIn(self.paths[1],a.log_ctrl.GetValue())
        f.book.SetSelection(1)
        self.gates[self.paths[0]].set()
        self.wait(lambda: c.state=='running')
        self.assertEqual(a.state,'done')
        self.assertEqual(f.current,b)
        self.assertTrue(a.cb_dst.IsEnabled())
        self.assertEqual(b.state,'running')
        c.on_stop(None)
        self.wait(lambda:c.state=='cancelled')
        self.assertEqual(b.state,'running')
        self.assertFalse(b.cancel.is_set())
        self.gates[self.paths[1]].set()
        self.wait(lambda:not f.active)
        self.assertIn("Xong",f.book.GetPageText(1))
        f.on_run_all(None)
        self.wait(lambda:len(self.started)==4)
        self.assertEqual(self.started[-1][0],self.paths[2])
        self.assertFalse(f.pending)
        self.assertEqual(len(f.active),1)
        self.assertEqual(json.loads(self.settings.read_text(encoding='utf-8'))['parallel'],2)
        self.box.assert_not_called()

    def test_queued_cancellation_and_live_limit(self):
        f=self.frame
        f.open_separately(self.paths)
        a,b,c,d,e=f.tabs()
        f.limit.SetSelection(0)
        f.on_run_all(None)
        self.wait(lambda:len(self.started)==1)
        self.assertFalse(d.file_buttons[0].IsEnabled())
        d.on_stop(None)
        self.assertEqual(d.state,'cancelled')
        self.assertEqual(d.lst.GetItemText(0),'Đã huỷ')
        f.limit.SetSelection(2)
        f.on_limit(None)
        self.wait(lambda:len(self.started)==3)
        self.assertEqual(f.pending,[e])
        f.limit.SetSelection(0)
        f.on_limit(None)
        self.gates[self.paths[0]].set()
        self.wait(lambda:a.state=='done')
        self.assertEqual(len(f.active),2)
        self.assertEqual(f.pending,[e])
        b.on_stop(None)
        c.on_stop(None)
        self.wait(lambda:e.state=='running')
        self.assertEqual(len(f.active),1)
        self.assertEqual(len(self.started),4)
        self.assertNotIn(self.paths[3],[p for p,cfg in self.started])

    def test_conflict_checks(self):
        f=self.frame
        f.current.add_paths(self.paths[:1])
        f.on_new(None)
        f.current.add_paths(self.paths[:1])
        f.on_run_all(None)
        self.assertFalse(f.active)
        self.assertIn('cùng dùng',self.box.call_args.args[0])
        f.current.on_clear(None)
        clash=Path(self.paths[0]).with_suffix('.mp4')
        clash.touch()
        self.gates[str(clash)] = threading.Event()
        f.current.add_paths([str(clash)])
        f.on_run_all(None)
        self.assertFalse(f.active)
        self.assertIn('trùng nhau',self.box.call_args.args[0])
        f.current.dp_out.SetPath(str(self.dir/'output'))
        f.on_run_all(None)
        self.assertEqual(len(f.active),2)
        f.on_new(None)
        f.current.add_paths(self.paths[:1])
        f.current.on_go(None)
        self.assertFalse(f.pending)
        self.assertIn('cùng dùng',self.box.call_args.args[0])

    def test_close_busy_tab_then_exit(self):
        f=self.frame
        f.open_separately(self.paths[:4])
        f.on_run_all(None)
        a,b,c,d=f.tabs()
        self.box.return_value=wx.NO
        f.on_close_tab(None)
        self.assertEqual(len(f.active),2)
        self.assertFalse(a.cancel.is_set())
        self.box.return_value=wx.YES
        f.on_close_tab(None)
        self.wait(lambda:len(f.tabs())==3)
        self.assertIn(c,f.active)
        self.assertIn(b,f.active)
        f.book.SetSelection(2)
        f.on_close_tab(None)
        self.assertFalse(f.pending)
        self.assertEqual(len(f.tabs()),2)
        f.Close()
        self.wait(lambda: not f)
        self.assertNotIn(self.paths[3],[p for p,cfg in self.started])

    def test_multi_file_same_tab(self):
        f=self.frame
        t=f.current
        t.add_paths([self.paths[1],self.paths[0],self.paths[0]])
        self.assertEqual(t.paths(),self.paths[:2])
        t.on_go(None)
        self.wait(lambda:t.gauge.GetValue()==220)
        f.on_new(None)
        self.assertEqual(len(self.started),1)
        f.open_separately(self.paths[:3])
        self.assertEqual(len(f.tabs()),2)
        self.gates[self.paths[0]].set()
        self.wait(lambda:t.gauge.GetValue()==720)
        self.assertEqual(len(self.started),2)
        self.gates[self.paths[1]].set()
        self.wait(lambda:t.state=='done')
        f.on_close_tab(None)
        f.on_close_tab(None)
        self.assertEqual(len(f.tabs()),1)
        self.assertFalse(f.current.paths())

    def test_update_interlock(self):
        f = self.frame
        release = gui.updater.Release("2.0.0","0"*64,256)
        with patch.object(gui.updater,"latest",return_value=release):
            f.check_updates()
            self.wait(lambda:not f.checking)
        self.assertIn("2.0.0",f.btn_update.GetLabel())
        f.open_separately(self.paths[:3])
        f.on_run_all(None)
        self.assertFalse(f.btn_update.IsEnabled())
        with patch.object(gui.updater, "download",side_effect=RuntimeError("offline")) as download:
            f.on_update(None)
            download.assert_not_called()
            for gate in self.gates.values():
                gate.set()
            self.wait(lambda:not f.running)
            self.assertTrue(f.btn_update.IsEnabled())
            f.on_update(None)
            self.assertTrue(f.installing)
            f.current.on_go(None)
            self.assertFalse(f.running)
            self.wait(lambda:not f.installing)
            self.assertTrue(f.panel.IsEnabled())
            self.assertEqual(f.btn_update.GetLabel(),"Thử lại")
            download.assert_called_once()

    def test_many_tabs_and_layout(self):
        f=self.frame
        clips=[self.dir/("video %03d - kiểm tra & tên rất dài.mp4" % n) for n in range(25)]
        for clip in clips:
            clip.touch()
        f.open_separately([str(p) for p in clips])
        self.assertEqual(f.book.GetPageCount(),25)
        self.assertEqual(f.current.paths(),[str(clips[0])])
        f.book.SetSelection(24)
        self.assertEqual(f.current.paths(),[str(clips[24])])
        t=f.current
        t.cp.Expand()
        t.on_expand(None)
        self.assertGreaterEqual(t.lst.GetSize().height,115)
        self.assertLessEqual(t.log_ctrl.GetRect().Bottom,t.GetVirtualSize().height)
        self.assertLessEqual(t.dp_out.GetRect().Right,t.cp.GetPane().GetSize().width)
        for parent in [f.panel,t,t.cp.GetPane()]:
            for c in parent.Children:
                if isinstance(c,wx.Button) and c.GetLabel():
                    self.assertLess(c.GetTextExtent(c.GetLabel())[0],c.GetSize().width,c.GetLabel())

    def test_failed_worker_releases_slot(self):
        f=self.frame
        f.open_separately(self.paths[:2])
        a,b=f.tabs()
        f.limit.SetSelection(0)
        with self.assertLogs(level='ERROR'),patch.object(gui,'run_isolated',side_effect=[RuntimeError('simulated error'),dict(files=[])]):
            f.on_run_all(None)
            self.wait(lambda:not f.active)
        self.assertEqual(a.state,'error')
        self.assertEqual(b.state,'done')
        self.assertEqual(b.lst.GetItemText(0),'Bỏ qua')
        self.assertIn('simulated error',a.log_ctrl.GetValue())
        self.assertNotIn('simulated error',b.log_ctrl.GetValue())

if __name__=='__main__':
    unittest.main(verbosity=2)
