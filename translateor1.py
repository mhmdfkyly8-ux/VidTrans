# ===================================================================
# منع أي محاولة اتصال بالإنترنت (تعطيل Stanza نهائياً)
# ===================================================================
import os
import sys
from pathlib import Path
os.environ["STANZA_RESOURCES_DIR"] = ""
os.environ["ARGOS_DISABLE_AUTO_UPDATE"] = "1"
LOCAL_APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "VidTrans"
LOCAL_APP_DIR.mkdir(parents=True, exist_ok=True)

def get_base_path():
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS)
    return Path(__file__).parent

def resolve_resource_folder(rel_paths, default_subdir):
    """
    البحث عن مورد في:
    1) مجلد الحزمة/التطوير
    2) مجلد LOCAL_APP_DIR
    3) مسارات افتراضية
    وإرجاع أول مسار موجود.
    """
    base = get_base_path()
    candidates = [base / p for p in rel_paths]
    candidates += [LOCAL_APP_DIR / p for p in rel_paths]
    for c in candidates:
        if c.exists():
            return c
    return LOCAL_APP_DIR / default_subdir

# تحديد مسار الأدوات (ffmpeg/ffprobe) وأضفه إلى PATH الخاص بالعملية
def setup_tools_path():
    bin_candidates = [
        get_base_path(),
        LOCAL_APP_DIR / "bin",
        LOCAL_APP_DIR,
    ]
    for d in bin_candidates:
        if (d / "ffmpeg.exe").exists():
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            return d
    # إن لم يوجد، نضيف المسار الافتراضي على أي حال
    os.environ["PATH"] = str(LOCAL_APP_DIR / "bin") + os.pathsep + os.environ.get("PATH", "")
    return LOCAL_APP_DIR / "bin"

TOOLS_DIR = setup_tools_path()

def get_ffmpeg_path():
    for d in [get_base_path(), LOCAL_APP_DIR / "bin", LOCAL_APP_DIR]:
        p = d / "ffmpeg.exe"
        if p.exists():
            return str(p)
    return "ffmpeg"

def get_ffprobe_path():
    for d in [get_base_path(), LOCAL_APP_DIR / "bin", LOCAL_APP_DIR]:
        p = d / "ffprobe.exe"
        if p.exists():
            return str(p)
    return "ffprobe"

def get_whisper_model_path():
    # يبحث عن base.pt في الحزمة أو المجلد الثابت أو الكاش
    candidates = [
        get_base_path() / "base.pt",
        LOCAL_APP_DIR / "models" / "base.pt",
        LOCAL_APP_DIR / "base.pt",
        Path.home() / ".cache" / "whisper" / "base.pt",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return None

# تهيئة Argos بعد تحديد مساره (قبل استيراد package/translate)
def setup_argos():
    candidates = [
        get_base_path() / "argos_packages" / "packages",
        get_base_path() / "argos-translate" / "packages",
        LOCAL_APP_DIR / "argos_packages" / "packages",
        LOCAL_APP_DIR / "argos_packages",
        Path(os.path.expanduser("~")) / "AppData" / "Roaming" / "argos-translate" / "packages",
    ]
    for c in candidates:
        if (c / "en_ar").is_dir():
            os.environ["ARGOS_PACKAGES_DIR"] = str(c)
            import argostranslate.settings as argos_settings
            argos_settings.packages_dir = Path(c)
            return Path(c)
    # إذا لم يوجد، نستخدم المسار الثابت ونترك رسالة الخطأ لاحقاً
    fallback = LOCAL_APP_DIR / "argos_packages" / "packages"
    os.environ["ARGOS_PACKAGES_DIR"] = str(fallback)
    import argostranslate.settings as argos_settings
    argos_settings.packages_dir = fallback
    return fallback

ARGOS_DIR = setup_argos()   
        
import tempfile
import subprocess
import shutil
import re
from pathlib import Path

# متغيرات عامة تُحمّل في الخلفية
at = None
apkg = None
whisper = None

# ===================================================================
# مسارات موحدة للتطوير والتغليف (PyInstaller)
# ===================================================================
TMP_DIR = tempfile.gettempdir()

def get_base_path():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))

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
    base_path = get_base_path()
    os.environ["PATH"] = base_path + os.pathsep + os.environ.get("PATH", "")

def get_ffmpeg_path():
    ffmpeg_path = os.path.join(get_base_path(), "ffmpeg.exe")
    if os.path.exists(ffmpeg_path):
        return ffmpeg_path
    return "ffmpeg"

def get_ffprobe_path():
    ffprobe_path = os.path.join(get_base_path(), "ffprobe.exe")
    if os.path.exists(ffprobe_path):
        return ffprobe_path
    return "ffprobe"

# ===================================================================
# قاموس المصطلحات التقنية
# ===================================================================
TECH_GLOSSARY = {
    "API": "واجهة برمجة التطبيقات",
    "CPU": "وحدة المعالجة المركزية",
    "GPU": "وحدة معالجة الرسوميات",
    "RAM": "ذاكرة الوصول العشوائي",
    "SSD": "قرص صلب حالة صلبة",
    "HDD": "قرص صلب تقليدي",
    "USB": "منفذ يو إس بي",
    "AI": "الذكاء الاصطناعي",
    "ML": "التعلم الآلي",
    "DL": "التعلم العميق",
    "NLP": "معالجة اللغة الطبيعية",
    "CV": "رؤية الحاسوب",
    "GUI": "واجهة المستخدم الرسومية",
    "CLI": "واجهة سطر الأوامر",
    "OS": "نظام التشغيل",
    "IDE": "بيئة التطوير المتكاملة",
    "SDK": "مجموعة أدوات التطوير",
    "JSON": "جيسون",
    "XML": "إكس إم إل",
    "HTML": "لغة ترميز النصوص التشعبية",
    "CSS": "أوراق الأنماط المتتالية",
    "JS": "جافا سكريبت",
    "Python": "بايثون",
    "Java": "جافا",
    "C++": "سي بلس بلس",
    "C#": "سي شارب",
    "PHP": "بي إتش بي",
    "SQL": "إس كيو إل",
    "NoSQL": "نو إس كيو إل",
    "Git": "جيت",
    "GitHub": "جيت هاب",
    "VPN": "شبكة خاصة افتراضية",
    "IP": "بروتوكول الإنترنت",
    "IPv4": "الإصدار الرابع من بروتوكول الإنترنت",
    "IPv6": "الإصدار السادس من بروتوكول الإنترنت",
}

def translate_tech_terms(text):
    for eng, ar in TECH_GLOSSARY.items():
        text = re.sub(r'\b' + re.escape(eng) + r'\b', ar, text, flags=re.IGNORECASE)
    return text

def force_translate(text, source='en', target='ar'):
    try:
        translated = at.translate(text, source, target)
        translated = translate_tech_terms(translated)
        return translated
    except Exception:
        try:
            sentences = re.split(r'(?<=[.!?])\s+', text)
            translated_sentences = []
            for sent in sentences:
                if sent.strip():
                    translated_sentences.append(at.translate(sent, source, target))
            return ' '.join(translated_sentences)
        except Exception:
            return text

def patch_stanza():
    """تعطيل Stanza لمنع أي اتصال بالإنترنت ومشكلة sentences"""
    try:
        import stanza
        stanza.download = lambda *args, **kwargs: None

        class DummySentence:
            def __init__(self, text):
                self.text = text
                self.words = []

        class DummyDocument:
            def __init__(self, text):
                self.sentences = [DummySentence(text)]
                self.text = text

        class DummyPipeline:
            def __init__(self, *args, **kwargs):
                pass
            def __call__(self, text):
                return DummyDocument(text)

        stanza.Pipeline = DummyPipeline
    except ImportError:
        pass

# ===================================================================
# تهيئة Argos Translate
# ===================================================================
def _resolve_argos_packages_dir():
    base = get_base_path()
    candidates = [
        os.path.join(base, "argos_packages", "packages"),
        os.path.join(base, "argos-translate", "packages"),
        os.path.join(base, "argos_packages"),
        os.path.join(base, "argos-translate"),
        os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "argos-translate", "packages"),
    ]
    for c in candidates:
        if os.path.isdir(c) and os.path.isdir(os.path.join(c, "en_ar")):
            return Path(c)
    for c in candidates:
        if os.path.isdir(c):
            return Path(c)
    return Path(os.path.expanduser("~")) / "AppData" / "Roaming" / "argos-translate" / "packages"

# ===================================================================
# المكتبات الأساسية للواجهة فقط (خفيفة وسريعة)
# ===================================================================
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
import threading
import warnings

warnings.filterwarnings("ignore", message="FP16 is not supported")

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

        self.create_widgets()
        threading.Thread(target=self.load_models_background, daemon=True).start()

    def load_models_background(self):
        global at, apkg, whisper

        self.root.after(0, lambda: self.lbl_status.config(text="⏳ جاري تحميل النماذج...", fg="blue"))

        try:
            # 1) تعطيل Stanza قبل استيراد Argos
            patch_stanza()

            # 2) ضبط مسار Argos قبل الاستيراد
            pkgs_path = _resolve_argos_packages_dir()
            os.environ["ARGOS_PACKAGES_DIR"] = str(pkgs_path)

            import argostranslate.settings as argos_settings
            argos_settings.packages_dir = pkgs_path

            import argostranslate.package as _apkg
            import argostranslate.translate as _at
            apkg = _apkg
            at = _at

            if hasattr(apkg, "packages_dir"):
                apkg.packages_dir = pkgs_path

            packages_dir = str(pkgs_path)
            if not os.path.exists(os.path.join(packages_dir, "en_ar")):
                msg = f"نموذج en_ar غير موجود في:\n{packages_dir}"
                self.root.after(0, lambda m=msg: messagebox.showerror("خطأ", m))
                self.root.after(0, lambda: self.lbl_status.config(text="❌ النماذج غير مكتملة", fg="red"))
                return

            # 3) تحميل Whisper
            import whisper as _whisper
            whisper = _whisper

            base_path = get_base_path()
            candidates = [
                os.path.join(base_path, "base.pt"),
                os.path.join(base_path, "argos_packages", "packages", "whisper_models", "base.pt"),
                os.path.join(base_path, "argos-translate", "packages", "whisper_models", "base.pt"),
                os.path.join(os.path.expanduser("~"), ".cache", "whisper", "base.pt"),
            ]
            whisper_path = next((p for p in candidates if os.path.exists(p)), None)

            if not whisper_path:
                msg = "نموذج Whisper (base.pt) غير موجود!"
                self.root.after(0, lambda m=msg: messagebox.showerror("خطأ", m))
                self.root.after(0, lambda: self.lbl_status.config(text="❌ النموذج غير موجود", fg="red"))
                return

            self.whisper_model = whisper.load_model(whisper_path, device="cpu")

            # 4) التحقق من حزم Argos المثبتة
            installed = apkg.get_installed_packages()
            if not any(pkg.from_code == "en" and pkg.to_code == "ar" for pkg in installed):
                msg = "نموذج en_ar غير مثبت في Argos"
                self.root.after(0, lambda m=msg: messagebox.showerror("خطأ", m))
                self.root.after(0, lambda: self.lbl_status.config(text="❌ النماذج غير مكتملة", fg="red"))
                return

            self.models_loaded = True
            self.root.after(0, lambda: self.lbl_status.config(text="✅ النماذج جاهزة (بدون إنترنت)", fg="green"))
            self.root.after(0, lambda: self.btn_translate.config(state=tk.NORMAL))

        except Exception as exc:
            msg = str(exc)
            self.root.after(0, lambda m=msg: messagebox.showerror("خطأ", f"فشل تحميل النماذج:\n{m}"))
            self.root.after(0, lambda: self.lbl_status.config(text="❌ فشل التحميل", fg="red"))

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

        self.is_running = True
        self.btn_translate.config(state=tk.DISABLED, text="⏳ جاري الدمج...")
        self.progress.start()
        self.txt_result.insert(tk.END, "⏳ جاري دمج الترجمة...\n")
        self.txt_result.see(tk.END)

        def burn_thread():
            try:
                srt_path = os.path.join(TMP_DIR, "temp_subtitle.srt")
                with open(srt_path, "w", encoding="utf-8") as f:
                    for i, seg in enumerate(self.subtitle_segments, start=1):
                        f.write(f"{i}\n")
                        f.write(f"{self.format_time(seg['start'])} --> {self.format_time(seg['end'])}\n")
                        f.write(f"{seg['translated']}\n\n")

                srt_ffmpeg = srt_path.replace("\\", "/")
                if len(srt_ffmpeg) > 1 and srt_ffmpeg[1] == ":":
                    srt_ffmpeg = srt_ffmpeg[0] + "\\:" + srt_ffmpeg[2:]

                ffmpeg_path = get_ffmpeg_path()
                cmd = [
                    ffmpeg_path, "-i", self.video_path,
                    "-vf", f"subtitles='{srt_ffmpeg}':force_style='FontSize=24,PrimaryColour=&HFFFFFF,OutlineColour=&H000000,Outline=2'",
                    "-c:a", "copy", save_path, "-y"
                ]
                subprocess.run(cmd, capture_output=True, check=True)
                if os.path.exists(srt_path):
                    os.remove(srt_path)

                self.root.after(0, lambda p=save_path: messagebox.showinfo("نجاح", f"تم الحفظ في:\n{p}"))
                self.root.after(0, lambda: self.lbl_status.config(text="✅ تم دمج الترجمة", fg="green"))
            except Exception as exc:
                msg = str(exc)
                self.root.after(0, lambda m=msg: messagebox.showerror("خطأ", f"فشل الدمج: {m}"))
            finally:
                self.is_running = False
                self.root.after(0, lambda: self.btn_translate.config(state=tk.NORMAL, text="🌐 ترجمة الفيديو إلى العربية"))
                self.root.after(0, lambda: self.progress.stop())

        threading.Thread(target=burn_thread, daemon=True).start()

    def start_translation(self):
        if self.is_running:
            return
        if not self.models_loaded:
            messagebox.showwarning("تنبيه", "النماذج لم تُحمّل بعد.")
            return
        if not self.video_path or not os.path.exists(self.video_path):
            messagebox.showwarning("تنبيه", "يرجى اختيار فيديو أولاً!")
            return

        self.is_running = True
        self.btn_translate.config(state=tk.DISABLED, text="⏳ جاري العمل...")
        self.progress.start()
        self.txt_result.insert(tk.END, "⏳ بدء الترجمة...\n")
        self.txt_result.see(tk.END)

        threading.Thread(target=self.translate_video, daemon=True).start()

    def translate_video(self):
        try:
            if not self.video_path or not os.path.exists(self.video_path):
                raise Exception("لا يوجد فيديو صالح.")

            # استيراد MoviePy عند الحاجة فقط لتسريع الإقلاع
            from moviepy import VideoFileClip

            audio_file = os.path.join(TMP_DIR, "temp_audio.wav")
            self.root.after(0, lambda: self.lbl_status.config(text="⏳ استخراج الصوت...", fg="blue"))
            video = VideoFileClip(self.video_path)
            try:
                video.audio.write_audiofile(audio_file, fps=16000, logger=None)
            finally:
                video.close()

            self.root.after(0, lambda: self.lbl_status.config(text="⏳ تقسيم الصوت...", fg="blue"))
            segments = self.split_audio(audio_file, segment_duration=600)

            model = self.whisper_model
            all_segments = []
            full_text = ""
            total = len(segments)
            offset = 0

            for i, seg in enumerate(segments):
                self.root.after(0, lambda i=i, total=total: self.lbl_status.config(text=f"⏳ معالجة مقطع {i+1}/{total}...", fg="blue"))
                result = model.transcribe(seg, language=None, fp16=False)
                for seg_item in result["segments"]:
                    start = seg_item["start"] + offset
                    end = seg_item["end"] + offset
                    text = seg_item["text"].strip()
                    if text:
                        if result.get("language") == "ja":
                            intermediate = force_translate(text, 'ja', 'en')
                            translated = force_translate(intermediate, 'en', 'ar')
                        else:
                            translated = force_translate(text, 'en', 'ar')

                        all_segments.append({
                            "start": start,
                            "end": end,
                            "original": text,
                            "translated": translated
                        })
                        full_text += text + " "
                offset += 600
                if os.path.exists(seg):
                    os.remove(seg)

            self.subtitle_segments = all_segments
            translated_full = "\n".join([seg["translated"] for seg in all_segments])
            self.root.after(0, lambda: self.display_result(full_text, translated_full))

            if os.path.exists(audio_file):
                os.remove(audio_file)

            self.root.after(0, lambda: self.lbl_status.config(text="✅ اكتملت الترجمة!", fg="green"))

        except Exception as exc:
            msg = str(exc)
            self.root.after(0, lambda m=msg: messagebox.showerror("خطأ", f"فشل الترجمة:\n{m}"))
            self.root.after(0, lambda m=msg: self.txt_result.insert(tk.END, f"❌ خطأ: {m}\n"))
        finally:
            self.is_running = False
            self.root.after(0, lambda: self.btn_translate.config(state=tk.NORMAL, text="🌐 ترجمة الفيديو إلى العربية"))
            self.root.after(0, lambda: self.progress.stop())

    def split_audio(self, audio_path, segment_duration=600):
        ffmpeg_path = get_ffmpeg_path()
        segments = []
        duration = self.get_audio_duration(audio_path)
        total_segments = int(duration // segment_duration) + (1 if duration % segment_duration > 0 else 0)
        for i in range(total_segments):
            start = i * segment_duration
            out_file = os.path.join(TMP_DIR, f"temp_segment_{i}.wav")
            cmd = [
                ffmpeg_path, "-i", audio_path, "-ss", str(start), "-t", str(segment_duration),
                "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", out_file, "-y"
            ]
            subprocess.run(cmd, capture_output=True, check=True)
            segments.append(out_file)
        return segments

    def get_audio_duration(self, audio_path):
        ffprobe_path = get_ffprobe_path()
        cmd = [
            ffprobe_path, "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", audio_path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        return float(result.stdout.strip())

    def format_time(self, seconds):
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        millis = int((seconds % 1) * 1000)
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"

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
                with open(path, "w", encoding="utf-8") as f:
                    for i, seg in enumerate(self.subtitle_segments, start=1):
                        f.write(f"{i}\n")
                        f.write(f"{self.format_time(seg['start'])} --> {self.format_time(seg['end'])}\n")
                        f.write(f"{seg['translated']}\n\n")
                messagebox.showinfo("نجاح", f"تم حفظ الترجمة في:\n{path}")
            except Exception as exc:
                messagebox.showerror("خطأ", f"فشل الحفظ: {exc}")

    def clear_text(self):
        self.txt_result.delete(1.0, tk.END)
        self.subtitle_segments = []

if __name__ == "__main__":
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