# -*- coding: utf-8 -*-
"""Whisper AutoSub – giao diện theo autosub_gui: kéo thả file/thư mục, list (Progress | File name | File path),
chọn ngôn ngữ nguồn / đích, bấm Go. Lõi nhận dạng: faster-whisper (nhanh) hoặc openai/whisper (bản gốc)."""
import json
import logging
import os
import subprocess
import sys
import threading
import time
import traceback

import wx

import subtitle_engine as se
import updater

APP_DIR = se.app_dir()
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
LOG_PATH = os.path.join(APP_DIR, "log.txt")

AUTO_LABEL = "Auto detect"
NONE_LABEL = "— Không dịch —"
MODELS = [("turbo", "turbo · đã kèm sẵn, không cần tải model")]
BACKENDS = [("faster", "faster-whisper · portable CPU/GPU")]
LANG_NAME = dict(se.LANGUAGES)
LANG_CODE = {v: k for k, v in se.LANGUAGES}
COLS = ["Trạng thái", "Tên file", "Đường dẫn", "Thời gian"]


def select(cb, text, default=0):
    """ComboBox/Choice readonly: chọn theo chuỗi, không có thì chọn mục mặc định."""
    if not cb.SetStringSelection(text):
        cb.SetSelection(default)


def load_settings():
    d = dict(src="zh", dst="vi", model=se.suggest_model(), preset="fast", backend="faster", device="auto",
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


class FileDrop(wx.FileDropTarget):
    def __init__(self, frame):
        super().__init__()
        self.frame = frame

    def OnDropFiles(self, x, y, filenames):
        wx.CallAfter(self.frame.add_paths, filenames)
        return True


class MainFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title=f"AutoSub Portable • Chỉ phụ đề • v{updater.VERSION}", size=(1180, 900))
        self.SetMinSize((1000, 780))
        self.cfg = load_settings()
        self.closing = False
        self.running = False
        self.checking = self.installing = self.restart = False
        self.release = None
        self.t_start = None
        self.sort_col, self.sort_rev = 1, False
        self.engine = se.Engine(log=lambda m: self.ui(self.append_log, m))
        self.build_ui()
        self.SetDropTarget(FileDrop(self))
        self.lst.SetDropTarget(FileDrop(self))
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.on_timer, self.timer)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Centre()
        self.Show()
        self.update_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda event: self.check_updates(), self.update_timer)
        self.update_timer.Start(6 * 60 * 60 * 1000)
        wx.CallAfter(self.check_updates)

    # ------------------------------------------------------------------ UI
    def build_ui(self):
        c = self.cfg
        p = wx.Panel(self)
        p.SetBackgroundColour("#F1F5F9")
        p.SetFont(wx.Font(10, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL, faceName="Segoe UI"))
        root = wx.BoxSizer(wx.VERTICAL)
        title = wx.StaticText(p, label="AutoSub Studio")
        title.SetFont(wx.Font(25, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD, faceName="Segoe UI"))
        title.SetForegroundColour("#0F172A")
        header = wx.BoxSizer(wx.HORIZONTAL)
        header.Add(title, 0, wx.ALIGN_CENTER_VERTICAL)
        header.AddStretchSpacer()
        self.update_status = wx.StaticText(p, label="v" + updater.VERSION)
        self.update_status.SetForegroundColour("#475569")
        header.Add(self.update_status, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        self.btn_update = wx.Button(p, label="Kiểm tra cập nhật", size=(190, 38))
        self.btn_update.Bind(wx.EVT_BUTTON, self.on_update)
        header.Add(self.btn_update, 0, wx.ALIGN_CENTER_VERTICAL)
        root.Add(header, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 20)
        subtitle = wx.StaticText(p, label="NHẬN DẠNG  /  DỊCH PHỤ ĐỀ  /  XUẤT SRT · VTT · TXT")
        subtitle.SetForegroundColour("#64748B")
        root.Add(subtitle, 0, wx.LEFT | wx.BOTTOM | wx.TOP, 20)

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
            top.Add(wx.StaticText(p, label=text), 0, wx.ALIGN_CENTER_VERTICAL)
            top.Add(ctrl, 1, wx.EXPAND)
        root.Add(top, 0, wx.EXPAND | wx.ALL, 8)

        root.Add(wx.StaticText(p, label="Kéo thả file video/audio hoặc cả thư mục vào cửa sổ · bấm tiêu đề cột để sắp xếp · "
                                        "Delete = xoá dòng đang chọn"), 0, wx.LEFT | wx.RIGHT, 8)

        self.lst = wx.ListCtrl(p, style=wx.LC_REPORT | wx.BORDER_THEME)
        for i, (name, w) in enumerate(zip(COLS, (90, 280, 480, 110))):
            self.lst.InsertColumn(i, name, width=w)
        self.lst.SetBackgroundColour("#FFFFFF")
        self.lst.SetForegroundColour("#1E293B")
        self.lst.Bind(wx.EVT_KEY_DOWN, self.on_key)
        self.lst.Bind(wx.EVT_LIST_COL_CLICK, self.on_col_click)
        root.Add(self.lst, 1, wx.EXPAND | wx.ALL, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, handler in (("Thêm file…", self.on_add_files), ("Thêm thư mục…", self.on_add_dir),
                               ("Xoá dòng chọn", self.on_remove_selected), ("Xoá hết", self.on_clear)):
            b = wx.Button(p, label=label)
            b.Bind(wx.EVT_BUTTON, handler)
            row.Add(b, 0, wx.RIGHT, 6)
        root.Add(row, 0, wx.LEFT | wx.RIGHT, 8)

        hint = wx.StaticText(p, label="Xuất phụ đề SRT, VTT hoặc TXT · chọn định dạng và nơi lưu trong Tuỳ chọn nâng cao.")
        hint.SetForegroundColour("#64748B")
        root.Add(hint, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 12)

        self.cp = wx.CollapsiblePane(p, label="Tuỳ chọn nâng cao")
        self.cp.Bind(wx.EVT_COLLAPSIBLEPANE_CHANGED, lambda e: self.Layout())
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
        self.btn_go = wx.Button(p, label="Bắt đầu xử lý", size=(155, 42))
        self.btn_go.SetBackgroundColour("#2563EB")
        self.btn_go.SetForegroundColour("#FFFFFF")
        self.btn_go.SetFont(self.btn_go.GetFont().Bold())
        self.btn_go.Bind(wx.EVT_BUTTON, self.on_go)
        self.btn_stop = wx.Button(p, label="Dừng", size=(90, 38))
        self.btn_stop.Bind(wx.EVT_BUTTON, self.on_stop)
        self.btn_stop.Disable()
        self.gauge = wx.Gauge(p, range=1000)
        self.lbl_time = wx.StaticText(p, label="⏱ 0.0s", size=(150, -1), style=wx.ALIGN_RIGHT)
        bot.Add(self.btn_go, 0, wx.RIGHT, 8)
        bot.Add(self.btn_stop, 0, wx.RIGHT, 8)
        bot.Add(self.gauge, 1, wx.ALIGN_CENTER_VERTICAL)
        bot.Add(self.lbl_time, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
        root.Add(bot, 0, wx.EXPAND | wx.ALL, 8)

        self.log_ctrl = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 110))
        root.Add(self.log_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        p.SetSizer(root)

        self.lockable = [self.cb_src, self.cb_dst, self.cb_model, self.cb_preset, self.cb_backend, self.cb_dev,
                         self.ck_offline, self.sp_chars, self.cb_lines, self.sp_dur, self.tx_prompt, self.ck_srt,
                         self.ck_vtt, self.ck_txt, self.ck_skip, self.dp_out]

    # ------------------------------------------------------------ helpers
    def ui(self, fn, *args):
        if not self.closing:
            wx.CallAfter(fn, *args)

    def append_log(self, msg):
        logging.info(msg)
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
        have = set(self.paths())
        added = 0
        for path in se.scan_media(raw):
            if path in have:
                continue
            idx = self.lst.InsertItem(self.lst.GetItemCount(), "0%")
            self.lst.SetItem(idx, 1, os.path.basename(path))
            self.lst.SetItem(idx, 2, path)
            self.lst.SetItem(idx, 3, "")
            have.add(path)
            added += 1
        if added:
            self.resort()
            self.lst.SetColumnWidth(1, wx.LIST_AUTOSIZE)
            self.lst.SetColumnWidth(2, wx.LIST_AUTOSIZE)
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

    def save_settings(self, c):
        data = dict(offline_translation=c["offline_translation"], src=c["src"], dst=c["dst"] or "", model=c["model"], preset=c["preset"], backend=c["backend"],
                    device=c["device"], free_vram=c["free_vram"], max_chars=c["max_chars"], max_lines=c["max_lines"],
                    max_dur=c["max_dur"], prompt=c["prompt"], srt="srt" in c["formats"], vtt="vtt" in c["formats"],
                    txt="txt" in c["formats"], outdir=c["outdir"], skip=c["skip_existing"])
        try:
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def set_running(self, running):
        self.running = running
        self.btn_update.Enable(not (running or self.checking or self.installing))
        self.btn_go.Enable(not running)
        self.btn_stop.Enable(running)
        for ctrl in self.lockable:
            ctrl.Enable(not running)
        if running:
            self.t_start = time.perf_counter()
            self.timer.Start(200)
        else:
            self.timer.Stop()
            self.on_timer(None)
            self.t_start = None

    def on_timer(self, _):
        if self.t_start:
            self.lbl_time.SetLabel("⏱ " + se.fmt_dur(time.perf_counter() - self.t_start))

    # ------------------------------------------------------------- events
    def update_label(self, status, button, ready=False):
        self.update_status.SetLabel(f"v{updater.VERSION}  ·  {status}")
        self.update_status.SetForegroundColour("#047857" if ready else "#475569")
        self.btn_update.SetLabel(button)
        self.btn_update.Enable(not (self.checking or self.installing or self.running))
        self.btn_update.GetParent().Layout()

    def check_updates(self, manual=False):
        if not self or self.closing or self.checking or self.installing:
            return
        self.checking = True
        self.update_label("Đang kiểm tra…", "Kiểm tra cập nhật")

        def worker():
            try:
                release = updater.latest()
            except Exception as exc:
                self.ui(self.checked, None, str(exc), manual)
            else:
                self.ui(self.checked, release, None, manual)
        threading.Thread(target=worker, daemon=True).start()

    def checked(self, release, error, manual):
        if not self or self.closing:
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
                self.append_log(f"Bạn đang dùng AutoSub v{updater.VERSION}, bản mới nhất.")

    def on_update(self, _):
        if self.running or self.checking or self.installing:
            return
        if not self.release:
            self.check_updates(manual=True)
            return
        release = self.release
        prompt = (f"Cài AutoSub v{release.version} từ GitHub ({updater.REPO}) và mở lại ứng dụng?\n\n"
                  "AutoSub sẽ giữ cài đặt, model và phụ đề. Danh sách tệp trong cửa sổ sẽ được xoá.")
        if wx.MessageBox(prompt, "Cập nhật AutoSub", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                         self) != wx.YES:
            return
        self.installing = True
        self.save_settings(self.read_cfg())
        self.btn_go.Disable()
        self.update_label("Đang tải và kiểm tra…", "Đang cập nhật…")

        def worker():
            try:
                files = updater.download(release)
                updater.install(files, release.version)
            except Exception as exc:
                self.ui(self.installed, str(exc))
            else:
                self.ui(self.installed, None)
        threading.Thread(target=worker, daemon=True).start()

    def installed(self, error):
        if not self or self.closing:
            return
        self.installing = False
        if error is not None:
            self.release = None
            self.btn_go.Enable()
            self.update_label("Cập nhật thất bại", "Thử lại")
            wx.MessageBox("Không cài được bản cập nhật.\n\n" + error, "AutoSub",
                          wx.OK | wx.ICON_ERROR, self)
            return
        self.restart = True
        self.Close()

    def on_col_click(self, evt):
        if self.running:
            return
        col = evt.GetColumn()
        self.sort_rev = (not self.sort_rev) if col == self.sort_col else False
        self.sort_col = col
        self.resort()

    def on_add_files(self, _):
        exts = ";".join("*" + e for e in sorted(se.MEDIA_EXTS))
        with wx.FileDialog(self, "Chọn file video/audio", wildcard="Media|%s|Tất cả|*.*" % exts,
                           style=wx.FD_OPEN | wx.FD_MULTIPLE) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.add_paths(dlg.GetPaths())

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

    def on_clear(self, _):
        if not self.running:
            self.lst.DeleteAllItems()

    def on_key(self, evt):
        if evt.GetKeyCode() == wx.WXK_DELETE:
            self.on_remove_selected()
        else:
            evt.Skip()

    def on_stop(self, _):
        self.engine.cancel.set()
        self.append_log("Đang dừng; tác vụ sẽ đóng trong khoảng 3 giây...")

    def on_go(self, _):
        if self.installing:
            return
        files = self.paths()
        if not files:
            wx.MessageBox("Chưa có file nào. Kéo thả file/thư mục vào cửa sổ trước.", "Whisper AutoSub", wx.OK | wx.ICON_INFORMATION)
            return
        cfg = self.read_cfg()
        output_keys = [os.path.normcase(os.path.abspath(os.path.join(cfg["outdir"] or os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]))) for path in files]
        if len(set(output_keys)) != len(output_keys):
            wx.MessageBox("Có file trùng tên đầu ra. Chọn thư mục lưu riêng hoặc đổi tên file trước để tránh ghi đè.", "Trùng tên đầu ra", wx.OK | wx.ICON_WARNING)
            return
        if cfg["backend"] == "openai" and not se.ensure_ffmpeg():
            wx.MessageBox("openai-whisper cần ffmpeg. Chạy install.bat (tự cài bằng winget) hoặc để ffmpeg.exe cạnh tool.\n"
                          "(faster-whisper thì không cần.)", "Thiếu ffmpeg", wx.OK | wx.ICON_ERROR)
            return
        self.save_settings(cfg)
        for p in files:
            self.set_row(p, "0%")
            self.set_row(p, "", 3)
        self.gauge.SetValue(0)
        self.engine.cancel.clear()
        self.set_running(True)
        threading.Thread(target=self.run_job, args=(list(files), cfg), daemon=True).start()

    def on_close(self, evt):
        if self.installing and evt.CanVeto():
            self.append_log("Đang cập nhật, vui lòng đợi.")
            evt.Veto()
            return
        if self.running and evt.CanVeto():
            self.engine.cancel.set()
            self.append_log("Đang dừng tác vụ. Đợi xử lý hiện tại kết thúc rồi đóng cửa sổ.")
            evt.Veto()
            return
        self.closing = True
        self.engine.cancel.set()
        self.Destroy()

    # ------------------------------------------------------------- worker
    def run_job(self, files, cfg):
        eng, n = self.engine, len(files)
        t_job = time.perf_counter()
        done, sum_audio, sum_proc = 0, 0.0, 0.0
        errors = 0
        for k, path in enumerate(files):
            if eng.cancel.is_set():
                break
            last = [-1]

            def cb(pct, k=k, path=path, last=last):
                ip = int(pct)
                if ip != last[0]:
                    last[0] = ip
                    self.ui(self.set_row, path, "%d%%" % ip)
                    self.ui(self.gauge.SetValue, int((k + pct / 100.0) * 1000 / n))

            try:
                from job_runner import run_isolated
                info = run_isolated(path, cfg, eng.cancel, cb, lambda m: self.ui(self.append_log, m))
                if info["files"]:
                    done += 1
                    sum_audio += info["audio"]
                    sum_proc += info["total"]
                    self.ui(self.set_row, path, "Xong · cần soát" if info.get("review_count") else "Xong")
                    self.ui(self.set_row, path, "%s (x%.1f)" % (se.fmt_dur(info["total"]), info["audio"] / max(info["total"], 0.001)), 3)
                else:
                    self.ui(self.set_row, path, "Bỏ qua")
            except se.Cancelled:
                eng.cancel.set()
                self.ui(self.set_row, path, "Đã dừng")
                break
            except Exception as e:
                errors += 1
                logging.exception("Lỗi xử lý %s", path)
                self.ui(self.set_row, path, "Lỗi")
                self.ui(self.append_log, "Lỗi %s: %s" % (os.path.basename(path), e))
        cancelled = eng.cancel.is_set()
        if cfg["free_vram"]:
            eng.unload()
        wall = time.perf_counter() - t_job
        if done:
            self.ui(self.append_log, "Tổng: %d file | audio %s | thời gian chạy %s | trung bình x%.1f so với thời gian thực"
                    % (done, se.fmt_dur(sum_audio), se.fmt_dur(wall), sum_audio / max(wall, 0.001)))
        if not cancelled:
            self.ui(self.gauge.SetValue, 1000)
        self.ui(self.append_log, "Đã dừng." if cancelled else "Hoàn tất: %d file thành công, %d file lỗi." % (done, errors))
        self.ui(self.set_running, False)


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
        wx.MessageBox("AutoSub Studio đang mở. Hãy dùng cửa sổ hiện tại để tránh chạy nhiều tác vụ cùng lúc.", "AutoSub Studio", wx.OK)
        return
    frame = MainFrame()
    app.MainLoop()
    if frame.restart:
        del checker
        subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(APP_DIR, "portable_boot.py")],
                         cwd=os.path.dirname(APP_DIR))


if __name__ == "__main__":
    main()
