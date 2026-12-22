# -*- coding: utf-8 -*-
"""AutoSub Studio. Each tab owns a batch, run one file at a time in isolated workers."""
import json
import logging
import os
import subprocess
import sys
import threading
import time

import wx

import subtitle_engine as se
import updater
from job_runner import run_isolated

APP_DIR = se.app_dir()
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
LOG_PATH = os.path.join(APP_DIR, "log.txt")

AUTO_LABEL = "Auto detect"
NONE_LABEL = "— Không dịch —"
MODELS = [("turbo", "turbo · có sẵn")]
BACKENDS = [("faster", "faster-whisper · portable CPU/GPU")]
LANG_NAME = dict(se.LANGUAGES)
LANG_CODE = {v: k for k, v in se.LANGUAGES}
COLS = ["Trạng thái", "Tên file", "Đường dẫn", "Thời gian"]


def select(cb, text, default=0):
    """ComboBox/Choice readonly: chọn theo chuỗi, không có thì chọn mục mặc định."""
    if not cb.SetStringSelection(text):
        cb.SetSelection(default)


def load_settings():
    d = dict(src="zh", dst="vi", model="turbo", preset="fast", backend="faster", device="auto",
             max_chars=42, max_lines=2, max_dur=7.0, prompt="", srt=True, vtt=False, txt=False, outdir="",
             skip=False, free_vram=True, offline_translation=False)
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            d.update(json.load(f))
    except Exception:
        pass
    # Migrate old settings without allowing voice generation in this edition.
    for key in ('voice', 'two_voices', 'reference', 'reference2'):
        d.pop(key, None)
    return d


class LanguageChoice(wx.ComboBox):
    """Readonly language picker with deterministic initial-letter navigation."""
    def __init__(self, parent, special):
        names = sorted(LANG_NAME.values(), key=str.casefold)
        super().__init__(parent, choices=[special] + names, style=wx.CB_READONLY)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_initial)

    def on_initial(self, event):
        key = event.GetUnicodeKey()
        if event.ControlDown() or event.AltDown() or not (65 <= key <= 90 or 97 <= key <= 122):
            event.Skip()
            return
        letter = chr(key).casefold()
        matches = [i for i in range(1, self.GetCount())
                   if self.GetString(i).casefold().startswith(letter)]
        if matches:
            current = self.GetSelection()
            target = next((i for i in matches if i > current), matches[0])
            self.SetSelection(target)
            changed = wx.CommandEvent(wx.wxEVT_COMBOBOX, self.GetId())
            changed.SetEventObject(self)
            changed.SetInt(target)
            changed.SetString(self.GetString(target))
            self.GetEventHandler().ProcessEvent(changed)


def settings_data(c):
    return dict(offline_translation=c["offline_translation"], src=c["src"], dst=c["dst"] or "",
                model=c["model"], preset=c["preset"], backend=c["backend"], device=c["device"],
                free_vram=c["free_vram"], max_chars=c["max_chars"], max_lines=c["max_lines"],
                max_dur=c["max_dur"], prompt=c["prompt"], srt="srt" in c["formats"],
                vtt="vtt" in c["formats"], txt="txt" in c["formats"], outdir=c["outdir"],
                skip=c["skip_existing"])


def choose_files(parent, title):
    exts = ";".join("*" + e for e in sorted(se.MEDIA_EXTS))
    with wx.FileDialog(parent, title, wildcard="Media|%s|Tất cả|*.*" % exts,
                       style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as dialog:
        return dialog.GetPaths() if dialog.ShowModal() == wx.ID_OK else []


class FileDrop(wx.FileDropTarget):
    def __init__(self, frame):
        super().__init__()
        self.frame = frame

    def OnDropFiles(self, x, y, filenames):
        self.frame.ui(self.frame.add_paths, list(filenames))
        return True


class JobTab(wx.ScrolledWindow):
    def __init__(self, owner, number, cfg):
        super().__init__(owner.book, style=wx.HSCROLL | wx.VSCROLL | wx.TAB_TRAVERSAL)
        self.owner = owner
        self.number = number
        self.cfg = cfg
        self.closing = False
        self.close_after_stop = False
        self.cancel = threading.Event()
        self.state = "idle"
        self.batch = None
        self.completed = None
        self.caption = "Tab %d" % number
        self.t_start = None
        self.sort_col, self.sort_rev = 1, False
        self.build_ui()
        self.SetScrollRate(10, 10)
        self.SetDropTarget(FileDrop(self))
        self.lst.SetDropTarget(FileDrop(self))
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.on_timer, self.timer)

    @property
    def running(self):
        return self.state in ("queued", "running", "stopping")

    # ------------------------------------------------------------------ UI
    def build_ui(self):
        c = self.cfg
        p = self
        p.SetBackgroundColour("#F1F5F9")
        p.SetFont(wx.Font(10, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL, faceName="Segoe UI"))
        root = wx.BoxSizer(wx.VERTICAL)
        top = wx.FlexGridSizer(0, 8, 6, 8)
        for col in (1, 3, 5, 7):
            top.AddGrowableCol(col, 1)
        self.cb_src = LanguageChoice(p, AUTO_LABEL)
        select(self.cb_src, AUTO_LABEL if c["src"] == "auto" else LANG_NAME.get(c["src"], AUTO_LABEL))
        self.cb_dst = LanguageChoice(p, NONE_LABEL)
        select(self.cb_dst, NONE_LABEL if not c["dst"] else LANG_NAME.get(c["dst"], NONE_LABEL))
        self.cb_model = wx.ComboBox(p, choices=[l for _, l in MODELS], style=wx.CB_READONLY)
        select(self.cb_model, dict(MODELS).get(c["model"], MODELS[0][1]), 0)
        self.cb_preset = wx.ComboBox(p, choices=[l for _, l in se.PRESET_LABELS], style=wx.CB_READONLY)
        select(self.cb_preset, dict(se.PRESET_LABELS).get(c["preset"], se.PRESET_LABELS[1][1]), 1)
        for text, ctrl in (("Ngôn ngữ nguồn", self.cb_src), ("Dịch sang", self.cb_dst),
                           ("Model", self.cb_model), ("Chế độ", self.cb_preset)):
            ctrl.SetMinSize((125, -1))
            top.Add(wx.StaticText(p, label=text), 0, wx.ALIGN_CENTER_VERTICAL)
            top.Add(ctrl, 1, wx.EXPAND)
        root.Add(top, 0, wx.EXPAND | wx.ALL, 8)

        root.Add(wx.StaticText(p, label="Kéo thả video, audio hoặc thư mục vào tab này. Các file trong cùng một tab sẽ chạy lần lượt."),
                 0, wx.LEFT | wx.RIGHT, 8)

        self.lst = wx.ListCtrl(p, style=wx.LC_REPORT | wx.BORDER_THEME)
        self.lst.SetMinSize((500, 115))
        for i, (name, w) in enumerate(zip(COLS, (130, 270, 440, 160))):
            self.lst.InsertColumn(i, name, width=w)
        self.lst.SetBackgroundColour("#FFFFFF")
        self.lst.SetForegroundColour("#1E293B")
        self.lst.Bind(wx.EVT_KEY_DOWN, self.on_key)
        self.lst.Bind(wx.EVT_LIST_COL_CLICK, self.on_col_click)
        root.Add(self.lst, 1, wx.EXPAND | wx.ALL, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.file_buttons = []
        for label, handler in (("Thêm file…", self.on_add_files), ("Thêm thư mục…", self.on_add_dir),
                               ("Xoá dòng chọn", self.on_remove_selected), ("Xoá hết", self.on_clear)):
            b = wx.Button(p, label=label)
            b.Bind(wx.EVT_BUTTON, handler)
            self.file_buttons.append(b)
            row.Add(b, 0, wx.RIGHT, 6)
        row.AddStretchSpacer()
        self.summary = wx.StaticText(p, label="Chưa có file")
        self.summary.SetForegroundColour("#334155")
        row.Add(self.summary, 0, wx.ALIGN_CENTER_VERTICAL)
        root.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        hint = wx.StaticText(p, label="Xuất phụ đề SRT, VTT hoặc TXT · chọn định dạng và nơi lưu trong Tuỳ chọn nâng cao.")
        hint.SetForegroundColour("#64748B")
        root.Add(hint, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 12)

        self.cp = wx.CollapsiblePane(p, label="Tuỳ chọn nâng cao", style=wx.CP_DEFAULT_STYLE | wx.CP_NO_TLW_RESIZE)
        self.cp.Bind(wx.EVT_COLLAPSIBLEPANE_CHANGED, self.on_expand)
        pane = self.cp.GetPane()
        adv = wx.BoxSizer(wx.VERTICAL)

        r0 = wx.BoxSizer(wx.HORIZONTAL)
        self.cb_backend = wx.Choice(pane, choices=[l for _, l in BACKENDS])
        select(self.cb_backend, dict(BACKENDS).get(c["backend"], BACKENDS[0][1]))
        self.cb_dev = wx.Choice(pane, choices=["auto", "cuda", "cpu"])
        self.cb_dev.SetStringSelection(c["device"])
        self.ck_free = wx.CheckBox(pane, label="Tự nhả model giữa các bước")
        self.ck_free.SetValue(True)
        self.ck_free.Disable()
        for text, ctrl in (("Engine", self.cb_backend), ("Thiết bị", self.cb_dev)):
            r0.Add(wx.StaticText(pane, label=text), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            r0.Add(ctrl, 0, wx.RIGHT, 14)
        r0.Add(self.ck_free, 0, wx.ALIGN_CENTER_VERTICAL)
        self.ck_offline = wx.CheckBox(pane, label="Dịch cục bộ (không giới hạn Google)")
        self.ck_offline.SetValue(bool(c["offline_translation"]))
        r0.Add(self.ck_offline, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 12)
        adv.Add(r0, 0, wx.ALL, 6)

        r1 = wx.BoxSizer(wx.HORIZONTAL)
        self.sp_chars = wx.SpinCtrl(pane, min=16, max=80, initial=int(c["max_chars"]), size=(70, -1))
        self.cb_lines = wx.Choice(pane, choices=["1", "2"])
        self.cb_lines.SetStringSelection(str(c["max_lines"]))
        self.sp_dur = wx.SpinCtrlDouble(pane, min=2.0, max=15.0, initial=float(c["max_dur"]), inc=0.5, size=(70, -1))
        for text, ctrl in (("Ký tự/dòng", self.sp_chars), ("Số dòng/cue", self.cb_lines), ("Tối đa giây/cue", self.sp_dur)):
            r1.Add(wx.StaticText(pane, label=text), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            r1.Add(ctrl, 0, wx.RIGHT, 14)
        adv.Add(r1, 0, wx.ALL, 6)

        r2 = wx.BoxSizer(wx.HORIZONTAL)
        r2.Add(wx.StaticText(pane, label="Gợi ý (tên riêng, thuật ngữ)"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.tx_prompt = wx.TextCtrl(pane, value=c["prompt"])
        r2.Add(self.tx_prompt, 1, wx.EXPAND)
        adv.Add(r2, 0, wx.EXPAND | wx.ALL, 6)

        r3 = wx.BoxSizer(wx.HORIZONTAL)
        self.ck_srt = wx.CheckBox(pane, label="SRT")
        self.ck_vtt = wx.CheckBox(pane, label="VTT")
        self.ck_txt = wx.CheckBox(pane, label="TXT")
        self.ck_skip = wx.CheckBox(pane, label="Bỏ qua file đã có sub")
        self.ck_srt.SetValue(bool(c["srt"]))
        self.ck_vtt.SetValue(bool(c["vtt"]))
        self.ck_txt.SetValue(bool(c["txt"]))
        self.ck_skip.SetValue(bool(c["skip"]))
        for ck in (self.ck_srt, self.ck_vtt, self.ck_txt, self.ck_skip):
            r3.Add(ck, 0, wx.RIGHT, 14)
        adv.Add(r3, 0, wx.ALL, 6)

        r4 = wx.BoxSizer(wx.HORIZONTAL)
        r4.Add(wx.StaticText(pane, label="Thư mục lưu kết quả (trống = cạnh file gốc)"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.dp_out = wx.DirPickerCtrl(pane, path=c["outdir"], style=wx.DIRP_USE_TEXTCTRL)
        r4.Add(self.dp_out, 1, wx.EXPAND)
        adv.Add(r4, 0, wx.EXPAND | wx.ALL, 6)
        pane.SetSizer(adv)
        root.Add(self.cp, 0, wx.EXPAND | wx.ALL, 8)

        bot = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_go = wx.Button(p, label="Chạy tab này", size=(155, 40))
        self.btn_go.SetBackgroundColour("#2563EB")
        self.btn_go.SetForegroundColour("#FFFFFF")
        self.btn_go.SetFont(self.btn_go.GetFont().Bold())
        self.btn_go.Bind(wx.EVT_BUTTON, self.on_go)
        self.btn_stop = wx.Button(p, label="Dừng tab", size=(115, 40))
        self.btn_stop.Bind(wx.EVT_BUTTON, self.on_stop)
        self.btn_stop.Disable()
        self.gauge = wx.Gauge(p, range=1000)
        self.lbl_time = wx.StaticText(p, label="⏱ 0.0s", size=(150, -1), style=wx.ALIGN_RIGHT)
        bot.Add(self.btn_go, 0, wx.RIGHT, 8)
        bot.Add(self.btn_stop, 0, wx.RIGHT, 8)
        bot.Add(self.gauge, 1, wx.ALIGN_CENTER_VERTICAL)
        bot.Add(self.lbl_time, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
        root.Add(bot, 0, wx.EXPAND | wx.ALL, 8)

        self.log_ctrl = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 95))
        root.Add(self.log_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        p.SetSizer(root)

        self.lockable = [self.cb_src, self.cb_dst, self.cb_model, self.cb_preset, self.cb_backend, self.cb_dev,
                         self.ck_offline, self.sp_chars, self.cb_lines, self.sp_dur, self.tx_prompt, self.ck_srt,
                         self.ck_vtt, self.ck_txt, self.ck_skip, self.dp_out] + self.file_buttons

    def on_expand(self, _):
        self.FitInside()
        self.Layout()

    # ------------------------------------------------------------ helpers
    def ui(self, fn, *args):
        if not self.closing:
            wx.CallAfter(self.deliver, fn, args)

    def deliver(self, fn, args):
        if not self.closing and self:
            fn(*args)

    def append_log(self, msg):
        logging.info("[Tab %d] %s", self.number, msg)
        if not self.closing:
            if self.log_ctrl.GetLastPosition() > 150000:
                self.log_ctrl.Remove(0, 50000)
            self.log_ctrl.AppendText(msg + "\n")

    def paths(self):
        return [self.lst.GetItemText(i, 2) for i in range(self.lst.GetItemCount())]

    def resort(self):
        """Sắp xếp list theo cột đang chọn (mặc định File name A→Z, tự nhiên, không phân biệt hoa/thường/dấu)."""
        col, rev = self.sort_col, self.sort_rev
        rows = [[self.lst.GetItemText(i, c) for c in range(4)] for i in range(self.lst.GetItemCount())]
        if col in (1, 2):
            rows.sort(key=lambda r: (se.natural_key(r[col]), se.natural_key(r[2])), reverse=rev)
        else:
            rows.sort(key=lambda r: (r[col], se.natural_key(r[1])), reverse=rev)
        self.lst.Freeze()
        self.lst.DeleteAllItems()
        for r in rows:
            idx = self.lst.InsertItem(self.lst.GetItemCount(), r[0])
            for c in (1, 2, 3):
                self.lst.SetItem(idx, c, r[c])
        self.lst.Thaw()

    def add_paths(self, raw):
        if self.running:
            self.append_log("Đang chạy – chờ xong hoặc bấm Dừng rồi hãy thêm file.")
            return
        have = {os.path.normcase(path) for path in self.paths()}
        added = 0
        for path in se.scan_media(raw):
            if os.path.normcase(path) in have:
                continue
            idx = self.lst.InsertItem(self.lst.GetItemCount(), "0%")
            self.lst.SetItem(idx, 1, os.path.basename(path))
            self.lst.SetItem(idx, 2, path)
            self.lst.SetItem(idx, 3, "")
            have.add(os.path.normcase(path))
            added += 1
        if added:
            self.resort()
            self.files_changed()
        else:
            self.append_log("Không tìm thấy file video/audio mới trong mục vừa thả.")

    def set_row(self, path, text, col=0):
        for i in range(self.lst.GetItemCount()):
            if self.lst.GetItemText(i, 2) == path:
                self.lst.SetItem(i, col, text)
                return

    def read_cfg(self):
        sel, dst = self.cb_src.GetValue(), self.cb_dst.GetValue()
        model = next((k for k, l in MODELS if l == self.cb_model.GetValue()), "turbo")
        preset = next((k for k, l in se.PRESET_LABELS if l == self.cb_preset.GetValue()), "balanced")
        backend = next((k for k, l in BACKENDS if l == self.cb_backend.GetStringSelection()), "faster")
        formats = {f for f, ck in (("srt", self.ck_srt), ("vtt", self.ck_vtt), ("txt", self.ck_txt)) if ck.GetValue()}
        return dict(
            src="auto" if sel == AUTO_LABEL else LANG_CODE.get(sel, "auto"),
            dst=None if dst == NONE_LABEL else LANG_CODE.get(dst),
            model=model, preset=preset, backend=backend, device=self.cb_dev.GetStringSelection(),
            offline_translation=self.ck_offline.GetValue(), voice=False,
            free_vram=self.ck_free.GetValue(),
            max_chars=self.sp_chars.GetValue(), max_lines=int(self.cb_lines.GetStringSelection()),
            max_dur=self.sp_dur.GetValue(), prompt=self.tx_prompt.GetValue().strip(),
            formats=formats or {"srt"}, outdir=self.dp_out.GetPath().strip(), skip_existing=self.ck_skip.GetValue())

    def files_changed(self):
        paths = self.paths()
        if len(paths) == 1:
            name = os.path.splitext(os.path.basename(paths[0]))[0]
            short_name = name if len(name) <= 20 else name[:18] + "…"
            self.caption = "%d · %s" % (self.number, short_name.replace("&", "&&"))
        else:
            self.caption = "Tab %d" % self.number
            if paths:
                self.caption += " · %d file" % len(paths)
        self.gauge.SetValue(0)
        self.lbl_time.SetLabel("⏱ 0.0s")
        self.completed = None
        self.set_state("idle")

    def set_state(self, state):
        self.state = state
        self.btn_go.Enable(not self.running)
        self.btn_stop.Enable(state in ("queued", "running"))
        self.btn_stop.SetLabel("Huỷ chờ" if state == "queued" else "Dừng tab")
        for ctrl in self.lockable:
            ctrl.Enable(not self.running)
        if state == "running":
            self.t_start = time.perf_counter()
            self.timer.Start(250)
        elif state != "stopping":
            self.timer.Stop()
            self.on_timer(None)
            self.t_start = None
        self.update_label()

    def update_label(self):
        count = self.lst.GetItemCount()
        label = {"idle": "", "queued": "Chờ", "running": "%d%%" % (self.gauge.GetValue() // 10),
                 "stopping": "Đang dừng", "cancelled": "Đã dừng", "done": "Xong",
                 "error": "Có lỗi"}[self.state]
        title = self.caption + ("  |  " + label if label else "")
        book = self.owner.book
        index = book.FindPage(self)
        if index != wx.NOT_FOUND and book.GetPageText(index) != title:
            book.SetPageText(index, title)
        self.summary.SetLabel(("%d file" % count if count else "Chưa có file") +
                              ("   ·   " + label if label else ""))
        self.Layout()

    def on_timer(self, _):
        if self.t_start:
            self.lbl_time.SetLabel("⏱ " + se.fmt_dur(time.perf_counter() - self.t_start))

    def on_col_click(self, evt):
        if self.running:
            return
        col = evt.GetColumn()
        self.sort_rev = (not self.sort_rev) if col == self.sort_col else False
        self.sort_col = col
        self.resort()

    def on_add_files(self, _):
        files = choose_files(self, "Thêm video/audio vào tab hiện tại")
        if files:
            self.add_paths(files)

    def on_add_dir(self, _):
        with wx.DirDialog(self, "Chọn thư mục (quét cả thư mục con)") as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.add_paths([dlg.GetPath()])

    def on_remove_selected(self, _=None):
        if self.running:
            return
        idx = self.lst.GetFirstSelected()
        rows = []
        while idx != -1:
            rows.append(idx)
            idx = self.lst.GetNextSelected(idx)
        for i in reversed(rows):
            self.lst.DeleteItem(i)
        if rows:
            self.files_changed()

    def on_clear(self, _):
        if not self.running:
            self.lst.DeleteAllItems()
            self.files_changed()

    def on_key(self, evt):
        if evt.GetKeyCode() == wx.WXK_DELETE:
            self.on_remove_selected()
        else:
            evt.Skip()

    def on_go(self, _):
        self.owner.submit([self])

    def on_stop(self, _):
        self.owner.stop(self)

    def enqueue(self, files, cfg):
        self.batch = (files, cfg)
        self.completed = None
        self.cancel.clear()
        self.gauge.SetValue(0)
        self.lbl_time.SetLabel("⏱ 0.0s")
        for i in range(len(files)):
            self.lst.SetItem(i, 0, "Chờ")
            self.lst.SetItem(i, 3, "")
        self.set_state("queued")

    def start(self):
        self.set_state("running")
        self.append_log("Bắt đầu xử lý %d file." % len(self.batch[0]))
        try:
            threading.Thread(target=self.run_job, args=self.batch, daemon=True).start()
        except Exception as exc:
            self.append_log("Không khởi động được tác vụ: %s" % exc)
            self.owner.finish(self, "error")

    def report_progress(self, path, pct, total):
        self.set_row(path, "%d%%" % pct)
        self.gauge.SetValue(total)
        self.update_label()

    def run_job(self, files, cfg):
        # Only the UI thread touches wx controls and the shared scheduler.
        t_job = time.perf_counter()
        done, errors, skipped, sum_audio = 0, 0, 0, 0.0
        state = "error"
        try:
            for k, path in enumerate(files):
                if self.cancel.is_set():
                    break
                last = -1

                def progress(pct):
                    nonlocal last
                    ip = max(0, min(100, int(pct)))
                    if ip != last:
                        last = ip
                        self.ui(self.report_progress, path, ip, (k * 100 + ip) * 10 // len(files))

                try:
                    progress(0)
                    info = run_isolated(path, cfg, self.cancel, progress, lambda m: self.ui(self.append_log, m))
                    if info["files"]:
                        done += 1
                        sum_audio += info["audio"]
                        self.ui(self.set_row, path, "Xong · cần soát" if info.get("review_count") else "Xong")
                        speed = info["audio"] / max(info["total"], 0.001)
                        self.ui(self.set_row, path, "%s (x%.1f)" % (se.fmt_dur(info["total"]), speed), 3)
                    else:
                        skipped += 1
                        self.ui(self.set_row, path, "Bỏ qua")
                except se.Cancelled:
                    self.cancel.set()
                    self.ui(self.set_row, path, "Đã dừng")
                    break
                except Exception as exc:
                    if self.cancel.is_set():
                        self.ui(self.set_row, path, "Đã dừng")
                        break
                    errors += 1
                    logging.exception("Lỗi xử lý %s", path)
                    self.ui(self.set_row, path, "Lỗi")
                    self.ui(self.append_log, "Lỗi %s: %s" % (os.path.basename(path), exc))
            wall = time.perf_counter() - t_job
            if done:
                self.ui(self.append_log, "Tổng: %d file | audio %s | thời gian chạy %s | trung bình x%.1f" %
                        (done, se.fmt_dur(sum_audio), se.fmt_dur(wall), sum_audio / max(wall, 0.001)))
            state = "cancelled" if self.cancel.is_set() else ("error" if errors else "done")
            if state != "cancelled":
                self.ui(self.append_log, "Hoàn tất: %d file thành công, %d bỏ qua, %d lỗi." %
                        (done, skipped, errors))
        except Exception as exc:
            logging.exception("Lỗi tab %d", self.number)
            self.ui(self.append_log, "Lỗi tác vụ: %s" % exc)
        finally:
            self.ui(self.owner.finish, self, state)


def check_conflicts(batches):
    # Each source has a shared recognition cache and a single review file.
    # The detected source language may be unknown until the worker writes.
    sources, outputs = {}, {}
    for tab, (paths, cfg) in batches:
        for path in paths:
            stem = os.path.splitext(os.path.basename(path))[0]
            base = os.path.join(cfg["outdir"] or os.path.dirname(path), stem)
            source = os.path.normcase(os.path.realpath(path))
            output = os.path.normcase(os.path.realpath(base))
            if source in sources:
                return "Tab %d và tab %d cùng dùng file %s.\nHãy giữ file này ở một tab." % (
                    sources[source], tab.number, os.path.basename(path))
            if output in outputs:
                where = ("Tab %d" % tab.number if outputs[output] == tab.number else
                         "Tab %d và tab %d" % (outputs[output], tab.number))
                return "%s có tên đầu ra trùng nhau:\n%s\nChọn thư mục lưu riêng để tránh ghi đè." % (where, base)
            sources[source] = outputs[output] = tab.number
    return None


class MainFrame(wx.Frame):
    def __init__(self, show=True):
        area = wx.GetClientDisplayRect()
        super().__init__(None, title=f"AutoSub Studio • Nhiều tab • v{updater.VERSION}",
                         size=(min(1220, area.width), min(875, area.height)))
        self.SetMinSize((min(980, area.width), min(575, area.height)))
        self.pending = []
        self.active = set()
        self.exiting = False
        self.checking = self.installing = self.restart = False
        self.release = None
        self.serial = 0
        defaults = load_settings()
        self.panel = panel = wx.Panel(self)
        panel.SetBackgroundColour("#F1F5F9")
        panel.SetFont(wx.Font(10, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL,
                              wx.FONTWEIGHT_NORMAL, faceName="Segoe UI"))
        root = wx.BoxSizer(wx.VERTICAL)
        header = wx.BoxSizer(wx.HORIZONTAL)
        title = wx.StaticText(panel, label="AutoSub Studio")
        title.SetFont(wx.Font(20, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL,
                              wx.FONTWEIGHT_BOLD, faceName="Segoe UI"))
        title.SetForegroundColour("#0F172A")
        header.Add(title, 0, wx.ALIGN_CENTER_VERTICAL)
        self.status = wx.StaticText(panel, label="")
        self.status.SetForegroundColour("#475569")
        header.Add(self.status, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 20)
        header.AddStretchSpacer()
        header.Add(wx.StaticText(panel, label="Chạy cùng lúc"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.limit = wx.Choice(panel, choices=["1 tab", "2 tab", "3 tab"])
        parallel = defaults.get("parallel", 2)
        self.limit.SetSelection((parallel if type(parallel) is int and 1 <= parallel <= 3 else 2) - 1)
        self.limit.SetToolTip("Chọn 1 tab nếu máy thiếu bộ nhớ. Giảm giới hạn không dừng các tab đang chạy.")
        self.limit.Bind(wx.EVT_CHOICE, self.on_limit)
        header.Add(self.limit, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        self.run_all = wx.Button(panel, label="Chạy tất cả", size=(145, 38))
        self.run_all.SetFont(self.run_all.GetFont().Bold())
        self.run_all.SetBackgroundColour("#166534")
        self.run_all.SetForegroundColour("#FFFFFF")
        self.run_all.SetToolTip("Chạy những tab có file, bỏ qua tab đã xong nếu nội dung và cài đặt chưa đổi.")
        self.run_all.Bind(wx.EVT_BUTTON, self.on_run_all)
        header.Add(self.run_all, 0, wx.ALIGN_CENTER_VERTICAL)
        root.Add(header, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 14)

        bar = wx.BoxSizer(wx.HORIZONTAL)
        shortcuts = []
        for label, key, handler, tip in (
            ("+ Tab mới", "T", self.on_new, "Tạo tab trống với cài đặt của tab đang xem"),
            ("Mỗi file một tab…", "O", self.on_split, "Chọn nhiều video hoặc audio và mở từng file trong tab riêng"),
            ("Đóng tab", "W", self.on_close_tab, "Đóng tab đang xem"),
        ):
            button = wx.Button(panel, label=label, size=(-1, 32))
            button.SetToolTip("%s (Ctrl+%s)" % (tip, key))
            button.Bind(wx.EVT_BUTTON, handler)
            self.Bind(wx.EVT_MENU, handler, id=button.GetId())
            shortcuts.append((wx.ACCEL_CTRL, ord(key), button.GetId()))
            bar.Add(button, 0, wx.RIGHT, 8)
        self.SetAcceleratorTable(wx.AcceleratorTable(shortcuts))
        bar.AddStretchSpacer()
        self.update_status = wx.StaticText(panel, label="v" + updater.VERSION)
        self.update_status.SetForegroundColour("#475569")
        bar.Add(self.update_status, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        self.btn_update = wx.Button(panel, label="Kiểm tra cập nhật", size=(175, 32))
        self.btn_update.Bind(wx.EVT_BUTTON, self.on_update)
        bar.Add(self.btn_update, 0, wx.ALIGN_CENTER_VERTICAL)
        root.Add(bar, 0, wx.EXPAND | wx.ALL, 12)
        self.book = wx.Notebook(panel)
        root.Add(self.book, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        panel.SetSizer(root)
        self.add_tab(defaults)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Centre()
        self.update_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda event: self.check_updates(), self.update_timer)
        if show:
            self.Show()
            self.update_timer.Start(6 * 60 * 60 * 1000)
            wx.CallAfter(self.check_updates)

    @property
    def running(self):
        return bool(self.active or self.pending)

    def update_label(self, status, button, ready=False):
        self.update_status.SetLabel(f"v{updater.VERSION}  ·  {status}")
        self.update_status.SetForegroundColour("#047857" if ready else "#475569")
        self.btn_update.SetLabel(button)
        self.btn_update.Enable(not (self.checking or self.installing or self.running))
        self.btn_update.GetParent().Layout()

    def check_updates(self, manual=False):
        if not self or self.exiting or self.checking or self.installing:
            return
        self.checking = True
        self.update_label("Đang kiểm tra…", "Kiểm tra cập nhật")

        def worker():
            try:
                release = updater.latest()
            except Exception as exc:
                wx.CallAfter(self.checked, None, str(exc), manual)
            else:
                wx.CallAfter(self.checked, release, None, manual)
        threading.Thread(target=worker, daemon=True).start()

    def checked(self, release, error, manual):
        if not self or self.exiting:
            return
        self.checking = False
        self.release = release
        if error is not None:
            self.update_label("Chưa kiểm tra được", "Thử lại")
            if manual:
                wx.MessageBox("Không kiểm tra được bản mới. Hãy kiểm tra kết nối mạng.\n\n" + error,
                              "Cập nhật AutoSub", wx.OK | wx.ICON_WARNING, self)
        elif release:
            self.update_label("Có bản mới", f"Cập nhật v{release.version}", ready=True)
        else:
            self.update_label("Đã là bản mới nhất", "Kiểm tra cập nhật")
            if manual:
                self.current.append_log(f"Bạn đang dùng AutoSub v{updater.VERSION}, bản mới nhất.")

    def on_update(self, _):
        if self.running or self.checking or self.installing:
            return
        if not self.release:
            self.check_updates(manual=True)
            return
        release = self.release
        prompt = (f"Cài AutoSub v{release.version} từ GitHub ({updater.REPO}) và mở lại ứng dụng?\n\n"
                  "AutoSub sẽ giữ cài đặt, model và phụ đề. Danh sách file trong các tab sẽ đóng khi khởi động lại.")
        if wx.MessageBox(prompt, "Cập nhật AutoSub", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                         self) != wx.YES:
            return
        self.installing = True
        self.save_settings(self.read_cfg())
        self.panel.Disable()
        self.update_label("Đang tải và kiểm tra…", "Đang cập nhật…")

        def worker():
            try:
                files = updater.download(release)
                updater.install(files, release.version)
            except Exception as exc:
                wx.CallAfter(self.installed, str(exc))
            else:
                wx.CallAfter(self.installed, None)
        threading.Thread(target=worker, daemon=True).start()

    def installed(self, error):
        if not self or self.exiting:
            return
        self.installing = False
        if error is not None:
            self.release = None
            self.panel.Enable()
            self.update_label("Cập nhật thất bại", "Thử lại")
            wx.MessageBox("Không cài được bản cập nhật.\n\n" + error, "AutoSub",
                          wx.OK | wx.ICON_ERROR, self)
            return
        self.restart = True
        self.Close()

    @property
    def current(self):
        return self.book.GetCurrentPage()

    # Compatibility with the portable language controls and regression tests.
    @property
    def cb_src(self):
        return self.current.cb_src

    @property
    def cb_dst(self):
        return self.current.cb_dst

    def read_cfg(self):
        return self.current.read_cfg()

    def tabs(self):
        return [self.book.GetPage(i) for i in range(self.book.GetPageCount())]

    def add_tab(self, cfg, select_page=True):
        self.serial += 1
        tab = JobTab(self, self.serial, cfg)
        self.book.AddPage(tab, tab.caption, select=select_page)
        self.refresh_counts()
        return tab

    def on_new(self, _):
        if not (self.exiting or self.installing):
            self.add_tab(settings_data(self.read_cfg()))

    def on_split(self, _):
        if self.exiting or self.installing:
            return
        paths = choose_files(self, "Mở mỗi file trong một tab riêng")
        if paths:
            self.open_separately(paths)

    def open_separately(self, paths):
        files = se.scan_media(paths)
        if not files:
            self.current.append_log("Không tìm thấy file video/audio.")
            return
        template = settings_data(self.read_cfg())
        current = self.current
        existing = {os.path.normcase(p): t for t in self.tabs() for p in t.paths()}
        first, duplicates = None, 0
        self.book.Freeze()
        try:
            for path in files:
                key = os.path.normcase(path)
                tab = existing.get(key)
                if tab is not None:
                    duplicates += 1
                    first = first or tab
                    continue
                if not current.running and not current.lst.GetItemCount():
                    tab = current
                else:
                    tab = self.add_tab(template.copy(), select_page=False)
                tab.add_paths([path])
                existing[key] = tab
                first = first or tab
            self.book.SetSelection(self.book.FindPage(first))
        finally:
            self.book.Thaw()
        if duplicates:
            first.append_log("Bỏ qua %d file đã có trong các tab." % duplicates)

    def refresh_counts(self):
        self.btn_update.Enable(not (self.running or self.checking or self.installing))
        self.status.SetLabel("%d tab   ·   %d đang chạy   ·   %d chờ" %
                             (self.book.GetPageCount(), len(self.active), len(self.pending)))
        self.status.GetParent().Layout()

    def save_settings(self, cfg):
        data = settings_data(cfg)
        data["parallel"] = self.limit.GetSelection() + 1
        try:
            with se.atomic_text(SETTINGS_PATH, encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            logging.exception("Không lưu được cài đặt")

    def on_limit(self, _):
        self.save_settings(self.read_cfg())
        self.dispatch()

    def on_run_all(self, _):
        self.submit(self.tabs(), all_tabs=True)

    def submit(self, tabs, all_tabs=False):
        if self.exiting or self.installing:
            return
        jobs = []
        for tab in tabs:
            if tab.running or not tab.lst.GetItemCount():
                continue
            batch = (tab.paths(), tab.read_cfg())
            if all_tabs and tab.completed == batch:
                continue
            jobs.append((tab, batch))
        if not jobs:
            msg = ("Không còn tab mới để chạy. Chọn “Chạy tab này” nếu muốn xử lý lại."
                   if all_tabs and any(t.lst.GetItemCount() for t in tabs)
                   else "Hãy thêm video hoặc audio trước khi chạy.")
            wx.MessageBox(msg, "AutoSub Studio", wx.OK | wx.ICON_INFORMATION, self)
            return
        reserved = [(t, t.batch) for t in self.tabs() if t.running]
        problem = check_conflicts(reserved + jobs)
        if problem:
            wx.MessageBox(problem, "Kiểm tra file", wx.OK | wx.ICON_WARNING, self)
            return
        self.save_settings(self.read_cfg())
        for tab, (files, cfg) in jobs:
            tab.enqueue(files, cfg)
            self.pending.append(tab)
        self.dispatch()

    def dispatch(self):
        if self.exiting:
            return
        while self.pending and len(self.active) < self.limit.GetSelection() + 1:
            tab = self.pending.pop(0)
            self.active.add(tab)
            tab.start()
        self.refresh_counts()

    def stop(self, tab):
        if tab.state == "queued":
            self.pending.remove(tab)
            self.finish(tab, "cancelled")
        elif tab.state == "running":
            tab.cancel.set()
            tab.set_state("stopping")
            tab.append_log("Đang dừng tab này…")

    def finish(self, tab, state):
        self.active.discard(tab)
        if state == "cancelled":
            tab.append_log("Đã dừng tab này.")
            for i in range(tab.lst.GetItemCount()):
                if tab.lst.GetItemText(i) == "Chờ":
                    tab.lst.SetItem(i, 0, "Đã huỷ")
        else:
            tab.gauge.SetValue(1000)
        if state == "done":
            tab.completed = tab.batch
        tab.batch = None
        tab.set_state(state)
        if self.exiting:
            if not self.active:
                self.destroy_frame()
            return
        if tab.close_after_stop:
            self.remove_tab(tab)
        self.dispatch()

    def on_close_tab(self, _):
        tab = self.current
        if self.exiting or self.installing or tab.close_after_stop:
            return
        if tab.running:
            confirm = wx.MessageBox("Dừng xử lý và đóng tab %d? Các tab khác vẫn tiếp tục." % tab.number,
                                    "Đóng tab", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self)
            if confirm != wx.YES:
                return
            if tab.running:
                tab.close_after_stop = True
                self.stop(tab)
                return
        self.remove_tab(tab)

    def remove_tab(self, tab):
        if self.book.GetPageCount() == 1:
            self.add_tab(settings_data(tab.read_cfg()))
        tab.closing = True
        tab.timer.Stop()
        self.book.DeletePage(self.book.FindPage(tab))
        self.refresh_counts()

    def destroy_frame(self):
        self.exiting = True
        self.update_timer.Stop()
        for tab in self.tabs():
            tab.closing = True
            tab.timer.Stop()
            tab.cancel.set()
        self.Destroy()

    def on_close(self, evt):
        if self.installing and evt.CanVeto():
            self.current.append_log("Đang cập nhật, vui lòng đợi.")
            evt.Veto()
            return
        if not evt.CanVeto() or not (self.active or self.pending):
            self.destroy_frame()
            return
        evt.Veto()
        if self.exiting:
            return
        answer = wx.MessageBox("Dừng tất cả các tab đang chạy, huỷ hàng đợi và thoát AutoSub?",
                               "Thoát AutoSub", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self)
        if answer != wx.YES:
            return
        self.exiting = True
        self.pending.clear()
        self.Disable()
        if not self.active:
            self.destroy_frame()
            return
        for tab in list(self.active):
            self.stop(tab)


def main():
    # pythonw không có stdout/stderr -> tqdm/whisper sẽ crash nếu không chuyển hướng
    if sys.stdout is None:
        sys.stdout = open(LOG_PATH, "a", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = sys.stdout
    logging.basicConfig(level=logging.INFO, filename=LOG_PATH, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(message)s")
    app = wx.App(False)
    checker = wx.SingleInstanceChecker("AutoSub-Portable-" + wx.GetUserId())
    if checker.IsAnotherRunning():
        wx.MessageBox("AutoSub Studio đang mở. Bấm Ctrl+T trong cửa sổ hiện tại để tạo tab mới.\n"
                      "Nếu chưa thấy nút Tab mới, hãy đợi xử lý xong rồi đóng và mở lại AutoSub.", "AutoSub Studio", wx.OK)
        return
    frame = MainFrame()
    app.MainLoop()
    if frame.restart:
        del checker
        subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(APP_DIR, "portable_boot.py")],
                         cwd=os.path.dirname(APP_DIR))


if __name__ == "__main__":
    main()
