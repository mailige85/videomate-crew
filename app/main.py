"""
VideoMate Crew 3.1 — Android Edition

Fix log vs 3.0
--------------
* ffmpeg is discovered from the APK's nativeLibraryDir (exec is blocked in the
  app's writable home dir on Android 10+, so it must live in lib/<abi>/),
  with a pure-python fallback that extracts "ffmpeg" from the APK assets and a
  PATH lookup for desktop runs.
* Watermark now passes an explicit `fontfile=` (ffmpeg has no fontconfig on
  Android) and is skipped cleanly for audio-only formats.
* "Best quality" switches to a single-file format when ffmpeg is missing,
  instead of failing on a required merge.
* Output dir falls back to the app's external files dir when the public
  Download folder is not writable; the real path is shown in the UI.
* All UI updates from worker threads go through Clock; queue state is guarded.
"""

import os
import shutil
import subprocess
import threading
import traceback
import zipfile

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.progressbar import ProgressBar
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.switch import Switch
from kivy.uix.textinput import TextInput
from kivy.utils import get_color_from_hex

APP_TITLE = "VideoMate Crew 3.1"
LOGO_TXT1 = "VideoMate Crew"
LOGO_TXT2 = "videomatecrew.app"

# ── Palette ──────────────────────────────────────────────────────────────────
BG = get_color_from_hex("#0D0D0D")
SURF = get_color_from_hex("#1A1A2E")
CARD = get_color_from_hex("#16213E")
ACCENT = get_color_from_hex("#BB86FC")
TEAL = get_color_from_hex("#03DAC6")
TEXT = get_color_from_hex("#E1E1E1")
DIM = get_color_from_hex("#777788")
ERR = get_color_from_hex("#CF6679")
WARN = get_color_from_hex("#FFB300")
OK = get_color_from_hex("#03DAC6")


# ── Android helpers ──────────────────────────────────────────────────────────
def _ctx():
    """Return the Android Activity, or None when running on desktop."""
    try:
        from android import mActivity
        return mActivity
    except Exception:
        return None


def _writable(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".wtest")
        with open(probe, "w") as fh:
            fh.write("1")
        os.remove(probe)
        return True
    except Exception:
        return False


def _pick_out_dir():
    """Public Download dir if writable, else app external files dir, else ~."""
    cands = []
    try:
        from android.storage import primary_external_storage_path
        cands.append(os.path.join(primary_external_storage_path(),
                                  "Download", "VideoMate"))
    except Exception:
        pass
    ctx = _ctx()
    if ctx is not None:
        try:
            ext = ctx.getExternalFilesDir(None)
            if ext is not None:
                cands.append(os.path.join(ext.getAbsolutePath(), "Download"))
        except Exception:
            pass
    cands.append(os.path.join(os.path.expanduser("~"), "Downloads", "VideoMate"))
    for cand in cands:
        if _writable(cand):
            return cand
    return cands[-1]


DL_DIR = _pick_out_dir()
TMP_DIR = os.path.join(DL_DIR, ".tmp")
if not _writable(TMP_DIR):
    TMP_DIR = DL_DIR


def _files_dir():
    ctx = _ctx()
    if ctx is None:
        return ""
    try:
        return ctx.getFilesDir().getAbsolutePath()
    except Exception:
        return ""


def _native_lib_dir():
    ctx = _ctx()
    if ctx is None:
        return ""
    try:
        return ctx.getApplicationInfo().nativeLibraryDir
    except Exception:
        return ""


def _apk_path():
    ctx = _ctx()
    if ctx is None:
        return ""
    try:
        return ctx.getApplicationInfo().sourceDir
    except Exception:
        return ""


def _extract_asset(asset_name, dest):
    """Pull assets/<asset_name> straight out of the APK zip (no JNI needed)."""
    apk = _apk_path()
    if not apk or not os.path.isfile(apk):
        return False
    try:
        with zipfile.ZipFile(apk) as zf:
            data = zf.read("assets/" + asset_name)
        with open(dest, "wb") as fh:
            fh.write(data)
        os.chmod(dest, 0o755)
        return True
    except Exception:
        return False


def _runs(binary):
    if not binary or not os.path.isfile(binary):
        return False
    try:
        res = subprocess.run([binary, "-version"], capture_output=True, timeout=25)
        return res.returncode == 0
    except Exception:
        return False


def find_ffmpeg():
    """Return (path, note). Empty path means 'no ffmpeg, watermark disabled'."""
    # 1) shipped as lib/<abi>/libffmpeg.so -> extracted & executable on install
    lib_dir = _native_lib_dir()
    if lib_dir:
        lib = os.path.join(lib_dir, "libffmpeg.so")
        if _runs(lib):
            return lib, "bundled"

    # 2) extract the asset copy from the APK into the private files dir
    files = _files_dir()
    if files:
        local = os.path.join(files, "ffmpeg")
        if not _runs(local):
            if _extract_asset("ffmpeg", local):
                os.chmod(local, 0o755)
        if _runs(local):
            return local, "extracted"

    # 3) desktop / PATH
    sys_bin = shutil.which("ffmpeg")
    if _runs(sys_bin):
        return sys_bin, "system"
    return "", "missing"


def find_font():
    """Font file for drawtext (Android has no fontconfig)."""
    files = _files_dir()
    if files:
        local = os.path.join(files, "font.ttf")
        if (not os.path.isfile(local)) or os.path.getsize(local) < 1000:
            _extract_asset("font.ttf", local)
        if os.path.isfile(local) and os.path.getsize(local) > 1000:
            return local
    for cand in ("/system/fonts/Roboto-Regular.ttf",
                 "/system/fonts/RobotoCondensed-Regular.ttf",
                 "/system/fonts/DroidSans.ttf"):
        if os.path.isfile(cand):
            return cand
    return ""


FFMPEG, FFMPEG_NOTE = find_ffmpeg()
FONT = find_font()


# ── Watermark ────────────────────────────────────────────────────────────────
def _esc(text):
    return (text.replace("\\", "\\\\").replace("'", "\\'")
                .replace(":", "\\:").replace("%", "\\%"))


def apply_watermark(src, dst, ffmpeg_bin, font_path):
    """Burn the text watermark in. Returns (ok, message)."""
    if not ffmpeg_bin or not os.path.isfile(ffmpeg_bin):
        shutil.copy2(src, dst)
        return True, "ffmpeg missing - watermark skipped"

    vf = (
        "drawtext=fontfile='{font}':text='{t1}':fontcolor=white@0.72:fontsize=26"
        ":x=w-tw-12:y=12:shadowcolor=black@0.8:shadowx=1:shadowy=1,"
        "drawtext=fontfile='{font}':text='{t2}':fontcolor=white@0.55:fontsize=15"
        ":x=w-tw-12:y=48:shadowcolor=black@0.8:shadowx=1:shadowy=1"
    ).format(font=_esc(font_path), t1=_esc(LOGO_TXT1), t2=_esc(LOGO_TXT2))

    cmd = [ffmpeg_bin, "-hide_banner", "-y", "-i", src,
           "-vf", vf,
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
           "-c:a", "aac", "-b:a", "128k",
           "-movflags", "+faststart", dst]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=1800)
        if res.returncode != 0:
            tail = (res.stderr or b"").decode("utf-8", "replace").strip()
            return False, tail[-400:] or "ffmpeg failed"
        return True, ""
    except Exception as exc:
        return False, str(exc)


# ── yt-dlp ───────────────────────────────────────────────────────────────────
def fetch_formats(url, has_ffmpeg):
    """Return (formats, title). First item is always the recommended one."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if info.get("_type") == "playlist":
        entries = info.get("entries") or []
        if entries:
            info = entries[0]

    title = info.get("title") or "video"
    result = []
    for fmt in info.get("formats") or []:
        fid = fmt.get("format_id", "")
        vcodec = fmt.get("vcodec") or "none"
        acodec = fmt.get("acodec") or "none"
        height = fmt.get("height") or 0
        ext = fmt.get("ext") or "mp4"
        tbr = fmt.get("tbr") or 0
        abr = fmt.get("abr") or 0
        has_v = vcodec != "none"
        has_a = acodec != "none"
        if has_v and has_a:
            ftype = "video+audio"
            label = "▶ {}p [{}] video+audio".format(height, ext.upper())
        elif has_v:
            ftype = "video-only"
            label = "🎬 {}p [{}] video only".format(height, ext.upper())
        elif has_a:
            ftype = "audio-only"
            brate = "{}kbps".format(int(abr)) if abr else ""
            label = "🎵 Audio [{}] {}".format(ext.upper(), brate).strip()
        else:
            continue
        result.append({"id": fid, "label": label, "height": height, "ext": ext,
                       "type": ftype, "tbr": tbr, "title": title})

    if has_ffmpeg:
        result.insert(0, {"id": "bestvideo+bestaudio/best",
                          "label": "⭐ Best quality (merged with ffmpeg)",
                          "height": 9999, "ext": "mp4", "type": "video+audio",
                          "tbr": 0, "title": title})
    else:
        result.insert(0, {"id": "best[acodec!=none][vcodec!=none]/best",
                          "label": "⭐ Best single file (no ffmpeg)",
                          "height": 9998, "ext": "mp4", "type": "video+audio",
                          "tbr": 0, "title": title})

    order = {"video+audio": 0, "video-only": 1, "audio-only": 2}
    result.sort(key=lambda f: (order[f["type"]], -f["height"], -f["tbr"]))
    return result, title


def _safe_name(name):
    base = os.path.splitext(os.path.basename(name))[0]
    clean = "".join(c for c in base if c.isalnum() or c in " _-")[:80]
    return clean or "video"


def download_item(url, fmt, out_dir, tmp_dir, watermark_on, ffmpeg_bin,
                  font_path, progress_cb, status_cb, done_cb):
    """Download one item, optionally burn the watermark, then report back."""
    import yt_dlp

    def hook(data):
        if data.get("status") == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 1
            pct = min(data.get("downloaded_bytes", 0) / total * 78.0, 78.0)
            Clock.schedule_once(lambda dt: progress_cb(pct), 0)

    opts = {
        "outtmpl": os.path.join(tmp_dir, "%(title)s.%(ext)s"),
        "format": fmt["id"],
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "progress_hooks": [hook],
        "merge_output_format": "mp4",
        "concurrent_fragment_downloads": 4,
        "retries": 5,
        "fragment_retries": 5,
    }
    if ffmpeg_bin:
        opts["ffmpeg_location"] = ffmpeg_bin

    tmp_file = None
    try:
        Clock.schedule_once(lambda dt: status_cb("Downloading…", ACCENT), 0)
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info.get("_type") == "playlist":
                info = (info.get("entries") or [{}])[0]
            tmp_file = ydl.prepare_filename(info)
            for cand in (tmp_file,
                         os.path.splitext(tmp_file)[0] + ".mp4",
                         os.path.splitext(tmp_file)[0] + ".mkv",
                         os.path.splitext(tmp_file)[0] + ".webm",
                         os.path.splitext(tmp_file)[0] + ".m4a"):
                if os.path.isfile(cand):
                    tmp_file = cand
                    break

        Clock.schedule_once(lambda dt: progress_cb(85), 0)
        if not tmp_file or not os.path.isfile(tmp_file):
            raise RuntimeError("downloaded file not found")

        want_wm = bool(watermark_on) and fmt["type"] != "audio-only"
        if want_wm and not ffmpeg_bin:
            want_wm = False
            Clock.schedule_once(
                lambda dt: status_cb("ffmpeg missing - saved without watermark", WARN), 0)

        final_ext = "mp4" if want_wm else (
            os.path.splitext(tmp_file)[1].lstrip(".") or "mp4")
        final = os.path.join(out_dir, _safe_name(tmp_file) + "." + final_ext)

        if want_wm:
            Clock.schedule_once(lambda dt: status_cb("Burning watermark…", WARN), 0)
            ok, msg = apply_watermark(tmp_file, final, ffmpeg_bin, font_path)
            if not ok:
                # keep the untouched download so nothing is lost
                try:
                    if os.path.isfile(final) and os.path.getsize(final) < 1024:
                        os.remove(final)
                except Exception:
                    pass
                Clock.schedule_once(
                    lambda dt: done_cb(False, "Watermark failed: " + msg), 0)
                return
            try:
                os.remove(tmp_file)
            except Exception:
                pass
        else:
            if os.path.exists(final):
                try:
                    os.remove(final)
                except Exception:
                    pass
            shutil.move(tmp_file, final)

        Clock.schedule_once(lambda dt: progress_cb(100), 0)
        Clock.schedule_once(lambda dt: done_cb(True, "Saved → " + final), 0)
    except Exception as exc:
        detail = str(exc).strip() or exc.__class__.__name__
        Clock.schedule_once(lambda dt: done_cb(False, detail[:220]), 0)


# ── UI helpers ───────────────────────────────────────────────────────────────
def mk_btn(text, color=ACCENT, **kw):
    return Button(text=text, background_normal="", background_color=color,
                  color=TEXT, font_size=dp(13), bold=True,
                  size_hint_y=None, height=dp(44), **kw)


def mk_lbl(text, color=TEXT, size=13, **kw):
    lbl = Label(text=text, color=color, font_size=dp(size),
                halign="left", valign="middle",
                shorten=True, shorten_from="right", **kw)
    lbl.bind(width=lambda inst, w: setattr(inst, "text_size", (w, None)))
    return lbl


def card(h):
    return BoxLayout(size_hint_y=None, height=dp(h), padding=dp(4), spacing=dp(6))


def cut(text, n):
    text = text or ""
    return text if len(text) <= n else text[:n - 1] + "…"


# ── Main layout ──────────────────────────────────────────────────────────────
class VMCLayout(BoxLayout):

    def __init__(self, **kw):
        super().__init__(orientation="vertical", padding=dp(10), spacing=dp(6), **kw)
        self._formats = []
        self._sel_fmt = None
        self._video_title = ""
        self._queue = []
        self._busy = False
        self._ffmpeg = FFMPEG
        self._font = FONT
        self._build()

    # ── build ────────────────────────────────────────────────────────────────
    def _build(self):
        hdr = card(46)
        hdr.add_widget(Label(
            text="[b][color=#BB86FC]Video[/color][color=#03DAC6]Mate[/color] Crew 3.1[/b]",
            markup=True, font_size=dp(19), color=TEXT, size_hint_x=0.62))
        ff_text = ("✅ ffmpeg ({})".format(FFMPEG_NOTE) if self._ffmpeg
                   else "⚠ no ffmpeg")
        self._ff_lbl = mk_lbl(ff_text, color=OK if self._ffmpeg else WARN,
                              size=11, size_hint_x=0.38)
        hdr.add_widget(self._ff_lbl)
        self.add_widget(hdr)

        url_row = card(46)
        self.url_in = TextInput(
            hint_text="Paste a video URL…", multiline=False, write_tab=False,
            background_color=SURF, foreground_color=TEXT, cursor_color=ACCENT,
            hint_text_color=DIM, font_size=dp(13), size_hint_x=0.54)
        url_row.add_widget(self.url_in)
        paste = mk_btn("Paste", color=SURF, size_hint_x=0.21)
        paste.bind(on_press=self._on_paste)
        url_row.add_widget(paste)
        fetch = mk_btn("Fetch", color=ACCENT, size_hint_x=0.25)
        fetch.bind(on_press=self._on_fetch)
        url_row.add_widget(fetch)
        self.add_widget(url_row)

        self.status = mk_lbl("Paste a URL, then tap Fetch", color=DIM,
                             size_hint_y=None, height=dp(28))
        self.add_widget(self.status)

        self.spinner = Spinner(
            text="── select quality / format ──", values=[], background_normal="",
            background_color=SURF, color=TEXT, font_size=dp(12),
            size_hint_y=None, height=dp(44))
        self.spinner.bind(text=self._on_fmt_select)
        self.add_widget(self.spinner)

        wm_row = card(38)
        wm_row.add_widget(mk_lbl("🎨 Burn watermark", size=13, size_hint_x=0.68))
        self.wm_switch = Switch(active=bool(self._ffmpeg), size_hint_x=0.32,
                                disabled=not bool(self._ffmpeg))
        wm_row.add_widget(self.wm_switch)
        self.add_widget(wm_row)

        self.prog = ProgressBar(max=100, value=0, size_hint_y=None, height=dp(12))
        self.add_widget(self.prog)
        self.prog_lbl = mk_lbl("", color=DIM, size=11, size_hint_y=None, height=dp(18))
        self.add_widget(self.prog_lbl)

        btn_row = card(46)
        dl_now = mk_btn("⬇  Download now", color=TEAL, size_hint_x=0.52)
        dl_now.bind(on_press=self._on_download_now)
        btn_row.add_widget(dl_now)
        add_q = mk_btn("+ Queue", color=SURF, size_hint_x=0.26)
        add_q.color = ACCENT
        add_q.bind(on_press=self._on_add_queue)
        btn_row.add_widget(add_q)
        clr = mk_btn("✖", color=SURF, size_hint_x=0.22)
        clr.color = ERR
        clr.bind(on_press=self._on_clear_queue)
        btn_row.add_widget(clr)
        self.add_widget(btn_row)

        self.add_widget(mk_lbl("Queue", color=ACCENT, size=12,
                               size_hint_y=None, height=dp(22)))
        scroll = ScrollView(size_hint_y=0.26, bar_width=dp(3))
        self.queue_lbl = Label(text="Empty", color=DIM, font_size=dp(11),
                               halign="left", valign="top", size_hint_y=None,
                               text_size=(dp(300), None))
        self.queue_lbl.bind(texture_size=lambda inst, ts: setattr(inst, "size", ts))
        scroll.add_widget(self.queue_lbl)
        self.add_widget(scroll)

        start_q = mk_btn("▶  Start queue", color=ACCENT)
        start_q.bind(on_press=self._on_start_queue)
        self.add_widget(start_q)

        path_row = card(26)
        path_row.add_widget(mk_lbl("💾 " + DL_DIR, color=DIM, size=10))
        self.add_widget(path_row)

    # ── small helpers ────────────────────────────────────────────────────────
    def _st(self, msg, color=DIM):
        self.status.text = msg
        self.status.color = color

    def _pct(self, value, msg=None):
        self.prog.value = value
        if msg is not None:
            self.prog_lbl.text = msg
        elif value >= 100:
            self.prog_lbl.text = ""

    def _on_paste(self, *_):
        try:
            from kivy.core.clipboard import Clipboard
            text = (Clipboard.paste() or "").strip()
            if text:
                self.url_in.text = text
                self._st("URL pasted", OK)
            else:
                self._st("Clipboard is empty", WARN)
        except Exception as exc:
            self._st("Paste failed: {}".format(exc), ERR)

    # ── fetch ────────────────────────────────────────────────────────────────
    def _on_fetch(self, *_):
        url = self.url_in.text.strip()
        if not url.lower().startswith("http"):
            self._st("⚠ Paste a valid URL first", WARN)
            return
        self._st("Fetching formats…", ACCENT)
        self.spinner.values = []
        self.spinner.text = "── fetching… ──"
        self._formats = []
        self._sel_fmt = None
        threading.Thread(target=self._fetch_worker, args=(url,), daemon=True).start()

    def _fetch_worker(self, url):
        try:
            fmts, title = fetch_formats(url, bool(self._ffmpeg))
            Clock.schedule_once(lambda dt: self._fetch_done(fmts, title), 0)
        except Exception as exc:
            msg = (str(exc) or exc.__class__.__name__)[:180]
            Clock.schedule_once(lambda dt: self._st("Error: " + msg, ERR), 0)

    def _fetch_done(self, fmts, title):
        self._formats = fmts
        self._video_title = title
        labels = [f["label"] for f in fmts]
        self.spinner.values = labels
        self.spinner.text = labels[0] if labels else "No formats found"
        self._sel_fmt = fmts[0] if fmts else None
        self._st("✅ {} formats · {}".format(len(fmts), cut(title, 42)), OK)

    def _on_fmt_select(self, _spinner, text):
        for fmt in self._formats:
            if fmt["label"] == text:
                self._sel_fmt = fmt
                break

    # ── download ─────────────────────────────────────────────────────────────
    def _start_one(self, url, fmt, on_done=None):
        return threading.Thread(
            target=download_item,
            args=(url, fmt, DL_DIR, TMP_DIR, self.wm_switch.active,
                  self._ffmpeg, self._font,
                  lambda p: Clock.schedule_once(lambda dt: self._pct(p), 0),
                  lambda m, c: Clock.schedule_once(lambda dt: self._st(m, c), 0),
                  on_done or self._dl_done),
            daemon=True)

    def _on_download_now(self, *_):
        if self._busy:
            self._st("⚠ Already downloading", WARN)
            return
        url = self.url_in.text.strip()
        if not url or not self._sel_fmt:
            self._st("⚠ Fetch formats first, then pick a quality", WARN)
            return
        self._busy = True
        self._pct(0, "Starting…")
        self._start_one(url, dict(self._sel_fmt)).start()

    def _dl_done(self, ok, msg):
        self._busy = False
        self._st(msg, OK if ok else ERR)
        if not ok:
            self._pct(0)

    # ── queue ────────────────────────────────────────────────────────────────
    def _on_add_queue(self, *_):
        url = self.url_in.text.strip()
        if not url or not self._sel_fmt:
            self._st("⚠ Fetch a URL first", WARN)
            return
        self._queue.append((url, dict(self._sel_fmt), self._video_title))
        self._refresh_q()
        self._st("Added · {} in queue".format(len(self._queue)), OK)

    def _on_clear_queue(self, *_):
        self._queue.clear()
        self._refresh_q()
        self._st("Queue cleared", DIM)

    def _refresh_q(self):
        if not self._queue:
            self.queue_lbl.text = "Empty"
            return
        lines = []
        for i, (_url, fmt, title) in enumerate(self._queue, 1):
            lines.append("{}. {}  [{}]".format(i, cut(title, 34),
                                               cut(fmt["label"], 26)))
        self.queue_lbl.text = "\n".join(lines)

    def _on_start_queue(self, *_):
        if self._busy:
            self._st("⚠ Already downloading", WARN)
            return
        if not self._queue:
            self._st("Queue is empty", WARN)
            return
        self._busy = True
        items = list(self._queue)
        self._queue.clear()
        self._refresh_q()
        self._st("Queue started · {} item(s)".format(len(items)), ACCENT)
        threading.Thread(target=self._queue_worker, args=(items,), daemon=True).start()

    def _queue_worker(self, items):
        total = len(items)
        for idx, (url, fmt, title) in enumerate(items, 1):
            def pct_cb(p, i=idx, t=total):
                overall = ((i - 1) * 100.0 + p) / t
                Clock.schedule_once(
                    lambda dt, v=overall, i=i, t=t:
                    self._pct(v, "Item {}/{} · {:.0f}%".format(i, t, v)), 0)

            done_evt = threading.Event()
            result = {"ok": True, "msg": ""}

            def on_done(ok, msg, _res=result, _evt=done_evt):
                _res["ok"], _res["msg"] = ok, msg
                _evt.set()

            Clock.schedule_once(
                lambda dt, i=idx, t=total, ti=title:
                self._st("[{}/{}] {}".format(i, t, cut(ti, 34)), ACCENT), 0)

            threading.Thread(
                target=download_item,
                args=(url, fmt, DL_DIR, TMP_DIR, self.wm_switch.active,
                      self._ffmpeg, self._font, pct_cb,
                      lambda m, c: Clock.schedule_once(lambda dt: self._st(m, c), 0),
                      on_done),
                daemon=True).start()
            done_evt.wait()

            if not result["ok"]:
                Clock.schedule_once(
                    lambda dt, msg=result["msg"]:
                    self._st("Error: " + msg, ERR), 0)

        Clock.schedule_once(lambda dt: self._st("✅ Queue complete", OK), 0)
        Clock.schedule_once(lambda dt: self._pct(100, "Done"), 0)
        Clock.schedule_once(lambda dt: setattr(self, "_busy", False), 0)


# ── App ──────────────────────────────────────────────────────────────────────
class VideoMateApp(App):
    title = APP_TITLE

    def build(self):
        Window.clearcolor = BG
        try:
            Window.softinput_mode = "below_target"
        except Exception:
            pass
        return VMCLayout()

    def on_start(self):
        self._ask_permissions()

    @staticmethod
    def _ask_permissions():
        """Ask for storage access so files can land in /sdcard/Download."""
        try:
            from android.permissions import request_permissions, Permission
        except Exception:
            return  # desktop run - nothing to ask for
        try:
            request_permissions([
                Permission.WRITE_EXTERNAL_STORAGE,
                Permission.READ_EXTERNAL_STORAGE,
            ])
        except Exception:
            pass

    def on_pause(self):
        return True

    def on_resume(self):
        pass


def _log_crash(exc_info):
    try:
        path = os.path.join(DL_DIR, "crash.log")
        with open(path, "a") as fh:
            fh.write("\n".join(traceback.format_exception(*exc_info)))
    except Exception:
        pass


if __name__ == "__main__":
    VideoMateApp().run()
