# -*- coding: utf-8 -*-
# ===================================================================
# منع أي محاولة اتصال بالإنترنت (تعطيل Stanza نهائياً)
# ===================================================================
import os
import sys
from pathlib import Path

os.environ["STANZA_RESOURCES_DIR"] = ""
os.environ["ARGOS_DISABLE_AUTO_UPDATE"] = "1"
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

LOCAL_APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "VidTrans"
LOCAL_APP_DIR.mkdir(parents=True, exist_ok=True)

import vidtrans_core as core

core.configure_runtime_environment()


def get_base_path():
    return str(core.get_base_path())


def get_ffmpeg_path():
    return core.get_ffmpeg_path()


def get_ffprobe_path():
    return core.get_ffprobe_path()


def patch_stanza():
    """تعطيل Stanza لمنع أي اتصال بالإنترنت ومشكلة sentences"""
    return core.patch_stanza()


# ===================================================================
# قاموس المصطلحات التقنية (للاستخدام البرمجي/التوافق)
# ===================================================================
TECH_GLOSSARY = dict(core.DEFAULT_TECH_GLOSSARY)


def translate_tech_terms(text):
    glossary = core.load_glossary()
    out = text or ""
    for term, target in sorted(glossary.mapping.items(), key=lambda kv: -len(kv[0])):
        out = glossary._replace_term(out, term, target)
    return out


# ===================================================================
# المكتبات الأساسية للواجهة فقط (خفيفة وسريعة)
# ===================================================================
import queue
import threading
import time
import warnings
import subprocess
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

warnings.filterwarnings("ignore", message="FP16 is not supported")

STATUS_LOADING = "⏳ جاري تحميل النماذج..."
STATUS_READY = "✅ النماذج جاهزة (بدون إنترنت)"
STATUS_BTN_TRANSLATE = "🌐 ترجمة الفيديو إلى العربية"


def set_app_user_model_id():
    """ضروري لويندوز لإظهار أيقونة البرنامج في شريط المهام بشكل صحيح"""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "MohamedFakiAli.SmartTranslator.1.0"
            )
        except Exception:
            pass


def set_window_icon(root):
    """تعيين الأيقونة للنافذة العلوية وشريط المهام"""
    try:
        icon_path = os.path.normpath(os.path.join(get_base_path(), "icon.ico"))
        if not os.path.exists(icon_path):
            return

        # 1) محاولة iconbitmap (يتطلب ico صالح)
        try:
            root.iconbitmap(default=icon_path)
        except Exception:
            try:
                root.iconbitmap(icon_path)
            except Exception:
                pass

        # 2) تأكيد عبر PIL مع تصغير الأيقونة إلى 32x32 لتظهر في شريط العنوان
        try:
            from PIL import Image, ImageTk
            img = Image.open(icon_path).convert("RGBA")
            img_small = img.resize((32, 32), Image.LANCZOS)
            photo = ImageTk.PhotoImage(img_small)
            root.iconphoto(True, photo)
            root._icon_photo = photo   # منع جمع القمامة
        except Exception:
            pass
    except Exception:
        pass


def fix_ffmpeg_path():
    core.configure_runtime_environment()


# ===================================================================
# الكلاس الرئيسي
# ===================================================================
class SmartTranslator:
    def __init__(self, root):
        self.root = root
        self.root.title("    🎬 مترجم الفيديو")
        set_window_icon(self.root)
        self.root.geometry("650x680")
        self.root.configure(bg="#f0f0f0")

        self.video_path = None
        self.subtitle_segments = []
        self.is_running = False
        self.original_filename = None
        self.whisper_model = None
        self.models_loaded = False

        # --- backend state (no visual changes) ---
        self._ui_queue = queue.Queue()
        self._state_lock = threading.Lock()
        self._pipeline = core.VidTransPipeline(log_cb=self._log_from_thread)
        self._closing = False

        self.create_widgets()
        self.root.after(40, self._drain_ui_queue)
        threading.Thread(target=self.load_models_background, daemon=True).start()

    # ------------------------------------------------------------------
    # Thread-safe Tk dispatcher (throttled / coalesced through a queue)
    # ------------------------------------------------------------------
    def _post_ui(self, fn):
        """Schedule a callable on the Tk main thread (safe from worker threads)."""
        try:
            self._ui_queue.put(fn)
        except Exception:
            pass

    def _drain_ui_queue(self):
        if self._closing:
            return
        try:
            for _ in range(100):
                try:
                    fn = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn()
                except Exception:
                    core.log_warning("UI callback failed", exc_info=True)
        finally:
            if not self._closing:
                try:
                    self.root.after(40, self._drain_ui_queue)
                except Exception:
                    pass

    def _log_from_thread(self, msg):
        core.log_info(msg)

    def _set_status(self, text, fg="blue"):
        def _apply():
            try:
                self.lbl_status.config(text=text, fg=fg)
            except Exception:
                pass
        self._post_ui(_apply)

    def _show_error(self, title, message):
        self._post_ui(lambda: messagebox.showerror(title, message))

    def _show_info(self, title, message):
        self._post_ui(lambda: messagebox.showinfo(title, message))

    def _show_warning(self, title, message):
        self._post_ui(lambda: messagebox.showwarning(title, message))

    # ------------------------------------------------------------------
    # Models loading (background, lazy, offline)
    # ------------------------------------------------------------------
    def load_models_background(self):
        self._set_status(STATUS_LOADING, "blue")
        try:
            self._pipeline.load_models()
            self.whisper_model = self._pipeline.whisper_model
            with self._state_lock:
                self.models_loaded = True

            def _ready():
                try:
                    self.lbl_status.config(text=STATUS_READY, fg="green")
                except Exception:
                    pass
                try:
                    self.btn_translate.config(state=tk.NORMAL)
                except Exception:
                    pass

            self._post_ui(_ready)
        except Exception as exc:
            msg = str(exc)
            core.log_error("load_models_background failed: %s" % msg, exc_info=True)
            self._show_error("خطأ", "فشل تحميل النماذج:\n%s" % msg)
            self._set_status("❌ فشل التحميل", "red")

    # ------------------------------------------------------------------
    # UI (layout untouched)
    # ------------------------------------------------------------------
    def create_widgets(self):
        frame_top = tk.Frame(self.root, bg="#f0f0f0")
        frame_top.pack(pady=10)

        tk.Button(frame_top, text="📂 اختيار فيديو", command=self.load_video, bg="#4CAF50", fg="white", font=("Arial", 11, "bold"), padx=12, pady=6).pack(side=tk.LEFT, padx=5)
        tk.Button(frame_top, text="▶️ تشغيل الفيديو", command=self.play_video, bg="#9C27B0", fg="white", font=("Arial", 11, "bold"), padx=12, pady=6).pack(side=tk.LEFT, padx=5)

        self.lbl_status = tk.Label(self.root, text="جاري تحميل النماذج...", fg="blue", bg="#f0f0f0", font=("Arial", 11))
        self.lbl_status.pack(pady=5)

        self.progress = ttk.Progressbar(self.root, orient="horizontal", length=450, mode="indeterminate")
        self.progress.pack(pady=5)

        self.btn_translate = tk.Button(self.root, text="🌐 ترجمة الفيديو إلى العربية", command=self.start_translation, bg="#2196F3", fg="white", font=("Arial", 14, "bold"), padx=25, pady=10, state=tk.DISABLED)
        self.btn_translate.pack(pady=10)

        self.txt_result = scrolledtext.ScrolledText(self.root, wrap=tk.WORD, height=14, font=("Arial", 12), bg="white")
        self.txt_result.pack(fill=tk.BOTH, expand=True, padx=20, pady=5)

        frame_bottom = tk.Frame(self.root, bg="#f0f0f0")
        frame_bottom.pack(pady=10)

        tk.Button(frame_bottom, text="📥 تحميل ملف الترجمة", command=self.save_subtitle, bg="#FFC107", fg="black", font=("Arial", 11, "bold"), padx=12, pady=6).pack(side=tk.LEFT, padx=5)
        tk.Button(frame_bottom, text="🎞️ دمج الترجمة مع الفيديو", command=self.burn_subtitles, bg="#607D8B", fg="white", font=("Arial", 11, "bold"), padx=12, pady=6).pack(side=tk.LEFT, padx=5)
        tk.Button(frame_bottom, text="🗑️ مسح النص", command=self.clear_text, bg="#f44336", fg="white", font=("Arial", 11, "bold"), padx=12, pady=6).pack(side=tk.LEFT, padx=5)

        # عبارة المطور
        lbl_credit = tk.Label(
            self.root,
            text="© 2026 Mohamed Faki Ali — تطوير وبرمجة | Developed by Mohamed Faki Ali",
            fg="#C60909",
            bg="#f0f0f0",
            font=("Arial", 10, "bold italic")
        )
        lbl_credit.pack(side=tk.BOTTOM, pady=(0, 8))

    def load_video(self):
        path = filedialog.askopenfilename(filetypes=[("فيديوهات", "*.mp4 *.avi *.mkv *.mov *.flv *.wmv *.m4v"), ("جميع", "*.*")])
        if path:
            self.video_path = path
            self.original_filename = os.path.basename(path)
            self.lbl_status.config(text=f"✅ {self.original_filename}", fg="green")
            core.log_info("Video selected: %s" % path)

    def play_video(self):
        if not self.video_path or not os.path.exists(self.video_path):
            messagebox.showwarning("تنبيه", "لا يوجد فيديو محمّل لتشغيله!")
            return
        try:
            if os.name == 'nt':
                os.startfile(self.video_path)
            else:
                subprocess.run(['xdg-open', self.video_path], check=True)
        except Exception as exc:
            core.log_error("play_video failed: %s" % exc, exc_info=True)
            messagebox.showerror("خطأ", f"فشل تشغيل الفيديو: {exc}")

    def burn_subtitles(self):
        if not self.subtitle_segments:
            messagebox.showwarning("تنبيه", "لا يوجد نص مترجم للدمج!")
            return
        if not self.video_path or not os.path.exists(self.video_path):
            messagebox.showwarning("تنبيه", "الرجاء تحميل فيديو أولاً!")
            return
        if not messagebox.askyesno("تأكيد", "⚠️ هذه العملية قد تستغرق وقتاً طويلاً. هل تريد المتابعة؟"):
            return

        save_path = filedialog.asksaveasfilename(defaultextension=".mp4", filetypes=[("فيديو", "*.mp4")])
        if not save_path:
            return

        with self._state_lock:
            self.is_running = True
            segments_snapshot = list(self.subtitle_segments)
            video_snapshot = self.video_path

        self.btn_translate.config(state=tk.DISABLED, text="⏳ جاري الدمج...")
        self.progress.start()
        self.txt_result.insert(tk.END, "⏳ جاري دمج الترجمة...\n")
        self.txt_result.see(tk.END)

        def burn_thread():
            try:
                core.burn_subtitles_into_video(video_snapshot, segments_snapshot, save_path)
                self._show_info("نجاح", f"تم الحفظ في:\n{save_path}")
                self._set_status("✅ تم دمج الترجمة", "green")
            except Exception as exc:
                m = str(exc)
                core.log_error("burn_subtitles failed: %s" % m, exc_info=True)
                self._show_error("خطأ", f"فشل الدمج: {m}")
            finally:
                with self._state_lock:
                    self.is_running = False

                def _reset():
                    try:
                        self.btn_translate.config(state=tk.NORMAL, text=STATUS_BTN_TRANSLATE)
                    except Exception:
                        pass
                    try:
                        self.progress.stop()
                    except Exception:
                        pass
                self._post_ui(_reset)

        threading.Thread(target=burn_thread, daemon=True).start()

    def start_translation(self):
        with self._state_lock:
            if self.is_running:
                return
            if not self.models_loaded:
                self._show_warning("تنبيه", "النماذج لم تُحمّل بعد.")
                return
            if not self.video_path or not os.path.exists(self.video_path):
                self._show_warning("تنبيه", "يرجى اختيار فيديو أولاً!")
                return
            self.is_running = True
            video_snapshot = self.video_path

        self.btn_translate.config(state=tk.DISABLED, text="⏳ جاري العمل...")
        self.progress.start()
        self.txt_result.insert(tk.END, "⏳ بدء الترجمة...\n")
        self.txt_result.see(tk.END)

        threading.Thread(target=self.translate_video, args=(video_snapshot,), daemon=True).start()

    def translate_video(self, video_path=None):
        video_snapshot = video_path or self.video_path
        try:
            if not video_snapshot or not os.path.exists(video_snapshot):
                raise Exception("لا يوجد فيديو صالح.")

            def status_cb(key):
                if key in ("probe", "extracting"):
                    self._set_status("⏳ استخراج الصوت...", "blue")
                elif key == "transcribing":
                    self._set_status("⏳ تقسيم الصوت...", "blue")
                elif key == "translating":
                    self._set_status("⏳ ترجمة النص...", "blue")
                elif key == "loading":
                    self._set_status(STATUS_LOADING, "blue")

            def progress_cb(stage, done, total):
                if stage == "transcribe" and total and done:
                    self._set_status(f"⏳ معالجة مقطع {min(done, total)}/{total}...", "blue")

            result = self._pipeline.run(video_snapshot, status_cb=status_cb, progress_cb=progress_cb)
            with self._state_lock:
                self.subtitle_segments = result["segments"]

            full_text = result["full_text"]
            translated_full = result["translated_full"]
            self._post_ui(lambda: self.display_result(full_text, translated_full))
            self._set_status("✅ اكتملت الترجمة!", "green")
        except Exception as exc:
            msg = str(exc)
            core.log_error("translate_video failed: %s" % msg, exc_info=True)
            self._show_error("خطأ", f"فشل الترجمة:\n{msg}")
            self._post_ui(lambda m=msg: self._insert_error_line(m))
        finally:
            with self._state_lock:
                self.is_running = False

            def _reset():
                try:
                    self.btn_translate.config(state=tk.NORMAL, text=STATUS_BTN_TRANSLATE)
                except Exception:
                    pass
                try:
                    self.progress.stop()
                except Exception:
                    pass
            self._post_ui(_reset)

    def _insert_error_line(self, msg):
        try:
            self.txt_result.insert(tk.END, f"❌ خطأ: {msg}\n")
            self.txt_result.see(tk.END)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Legacy helpers kept for compatibility (FFmpeg based, temp-safe)
    # ------------------------------------------------------------------
    def split_audio(self, audio_path, segment_duration=600):
        ffmpeg_path = get_ffmpeg_path()
        segments = []
        duration = self.get_audio_duration(audio_path)
        if duration <= 0:
            return segments
        total_segments = int(duration // segment_duration) + (1 if duration % segment_duration > 0 else 0)
        tmp_dir = tempfile.mkdtemp(prefix="VidTrans_split_")
        for i in range(total_segments):
            start = i * segment_duration
            out_file = os.path.join(tmp_dir, f"temp_segment_{i}.wav")
            cmd = [
                ffmpeg_path, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", str(start), "-i", audio_path, "-t", str(segment_duration),
                "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", out_file
            ]
            try:
                proc = core.run_subprocess(cmd)
                if proc.returncode != 0:
                    core.log_warning("split_audio ffmpeg failed: %s" % core._decode(proc.stderr)[-400:])
                    continue
            except Exception:
                core.log_warning("split_audio failed for segment %d" % i, exc_info=True)
                continue
            segments.append(out_file)
        return segments

    def get_audio_duration(self, audio_path):
        try:
            return float(core.probe_media(audio_path).get("duration") or 0.0)
        except Exception:
            core.log_warning("get_audio_duration failed", exc_info=True)
            return 0.0

    def format_time(self, seconds):
        return core.format_srt_time(seconds)

    def display_result(self, original, translated):
        self.txt_result.insert(tk.END, "\n" + "="*50 + "\n")
        self.txt_result.insert(tk.END, "📝 النص الأصلي:\n")
        self.txt_result.insert(tk.END, original.strip() + "\n")
        self.txt_result.insert(tk.END, "\n" + "-"*50 + "\n")
        self.txt_result.insert(tk.END, "🌐 الترجمة إلى العربية:\n")
        self.txt_result.insert(tk.END, translated + "\n")
        self.txt_result.insert(tk.END, "="*50 + "\n")
        self.txt_result.see(tk.END)

    def save_subtitle(self):
        if not self.subtitle_segments:
            messagebox.showwarning("تنبيه", "لا يوجد نص مترجم للحفظ!")
            return

        base_name = os.path.splitext(self.original_filename)[0] if self.original_filename else "translated"
        default_name = base_name + "_subtitle.srt"

        path = filedialog.asksaveasfilename(
            defaultextension=".srt",
            filetypes=[("SRT", "*.srt"), ("نص", "*.txt")],
            initialfile=default_name
        )
        if path:
            try:
                with self._state_lock:
                    snapshot = list(self.subtitle_segments)
                core.write_srt(snapshot, path)
                messagebox.showinfo("نجاح", f"تم حفظ الترجمة في:\n{path}")
            except Exception as exc:
                core.log_error("save_subtitle failed: %s" % exc, exc_info=True)
                messagebox.showerror("خطأ", f"فشل الحفظ: {exc}")

    def clear_text(self):
        self.txt_result.delete(1.0, tk.END)
        with self._state_lock:
            self.subtitle_segments = []


if __name__ == "__main__":
    core.configure_runtime_environment()
    core.setup_logging()
    core.install_excepthook()
    if os.environ.get("VIDTRANS_SELFTEST") == "1":
        sys.exit(core.run_selftest_from_env())
    core.block_network_if_requested()
    set_app_user_model_id()
    fix_ffmpeg_path()
    root = tk.Tk()
    app = SmartTranslator(root)
    try:
        import pyi_splash
        pyi_splash.close()
    except Exception:
        pass

    root.mainloop()
