# -*- coding: utf-8 -*-
"""
VidTrans backend/core module.

This module contains the offline media pipeline, speech recognition, translation
quality layer (context, glossary, protection/restoration, repetition guards),
background-music handling (lightweight vocal isolation + [MUSIC]/[LYRICS] tags),
logging and cleanup helpers.  It never touches Tkinter widgets; the GUI in
translateor1.py only calls the public functions/classes defined here.
"""

from __future__ import annotations

import os
import sys
import re
import json
import csv
import time
import math
import shutil
import socket
import tempfile
import threading
import subprocess
import unicodedata
import logging
from pathlib import Path
from collections import OrderedDict
from logging.handlers import RotatingFileHandler

# ---------------------------------------------------------------------------
# Global offline flags (must be set BEFORE importing argostranslate/whisper)
# ---------------------------------------------------------------------------
os.environ["ARGOS_DISABLE_AUTO_UPDATE"] = "1"
os.environ["STANZA_RESOURCES_DIR"] = ""
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_DATASETS_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

APP_NAME = "VidTrans"
LOCAL_APP_DIR = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / APP_NAME
LOG_DIR = LOCAL_APP_DIR / "logs"
LOG_FILE = LOG_DIR / "vidtrans.log"

# Tuning constants
AUDIO_SR = 16000
WHISPER_CHUNK_SECONDS = 600          # keep original 10-minute chunking
MUSIC_SIDE_RATIO_THRESHOLD = 0.04    # side/mid energy ratio that signals stereo music/ambience
MUSIC_MIN_GAP_SECONDS = 2.0          # minimum music-only gap to emit [MUSIC]
MUSIC_MIN_ENERGY = 0.0015            # RMS threshold for non-silent music-only gap
SEPARATION_BLOCK_SECONDS = 30
SEPARATION_OVERLAP_SECONDS = 1
TRANSLATION_CACHE_MAX = 4096
MUSIC_TAG = "[MUSIC]"
LYRICS_TAG = "[LYRICS]"

# Default technical glossary (kept identical to the original app's glossary)
DEFAULT_TECH_GLOSSARY = {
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
    "Agent": "وكيل ذكي",
    "paste": "لصق",
}

_LOGGER = None
_LOGGER_LOCK = threading.Lock()


# ===========================================================================
# Paths / environment / logging
# ===========================================================================
def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_base_path() -> Path:
    """Directory that contains bundled resources (PyInstaller _MEIPASS when frozen)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent


def get_local_app_dir() -> Path:
    try:
        LOCAL_APP_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return LOCAL_APP_DIR


def get_resource_path(*rel_parts) -> Path:
    """Resolve a resource first in the bundle, then in LOCAL_APP_DIR."""
    rel = Path(*rel_parts)
    for base in (get_base_path(), get_local_app_dir()):
        p = base / rel
        if p.exists():
            return p
    return get_base_path() / rel


def _first_existing(candidates, want_dir=False):
    for c in candidates:
        try:
            if (want_dir and os.path.isdir(c)) or ((not want_dir) and os.path.exists(c)):
                return Path(c)
        except Exception:
            continue
    return None


def get_ffmpeg_path() -> str:
    p = _first_existing([
        get_base_path() / "ffmpeg.exe",
        get_base_path() / "ffmpeg",
        get_local_app_dir() / "bin" / "ffmpeg.exe",
        get_local_app_dir() / "ffmpeg.exe",
        get_local_app_dir() / "bin" / "ffmpeg",
    ])
    return str(p) if p else "ffmpeg"


def get_ffprobe_path() -> str:
    p = _first_existing([
        get_base_path() / "ffprobe.exe",
        get_base_path() / "ffprobe",
        get_local_app_dir() / "bin" / "ffprobe.exe",
        get_local_app_dir() / "ffprobe.exe",
        get_local_app_dir() / "bin" / "ffprobe",
    ])
    return str(p) if p else "ffprobe"


def get_whisper_model_path():
    p = _first_existing([
        get_base_path() / "base.pt",
        get_base_path() / "argos_packages" / "packages" / "whisper_models" / "base.pt",
        get_base_path() / "argos-translate" / "packages" / "whisper_models" / "base.pt",
        get_local_app_dir() / "models" / "base.pt",
        get_local_app_dir() / "base.pt",
        Path.home() / ".cache" / "whisper" / "base.pt",
    ])
    return str(p) if p else None


def get_argos_packages_dir() -> Path:
    candidates = [
        get_base_path() / "argos_packages" / "packages",
        get_base_path() / "argos-translate" / "packages",
        get_local_app_dir() / "argos_packages" / "packages",
        get_local_app_dir() / "argos-translate" / "packages",
        Path(os.path.expanduser("~")) / "AppData" / "Roaming" / "argos-translate" / "packages",
    ]
    for c in candidates:
        if (c / "en_ar").is_dir():
            return c
    for c in candidates:
        if c.is_dir():
            return c
    return Path(os.path.expanduser("~")) / "AppData" / "Roaming" / "argos-translate" / "packages"


def configure_runtime_environment():
    """Put bundled tool dir on PATH and make sure offline env vars are set."""
    os.environ["ARGOS_DISABLE_AUTO_UPDATE"] = "1"
    os.environ["STANZA_RESOURCES_DIR"] = ""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    base = get_base_path()
    try:
        base_str = str(base)
        path_items = os.environ.get("PATH", "").split(os.pathsep)
        if base_str not in path_items:
            os.environ["PATH"] = base_str + os.pathsep + os.environ.get("PATH", "")
    except Exception:
        pass


def setup_logging(level=logging.INFO):
    global _LOGGER
    with _LOGGER_LOCK:
        if _LOGGER is not None:
            return _LOGGER
        logger = logging.getLogger("vidtrans")
        logger.setLevel(level)
        logger.propagate = False
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                str(LOG_FILE), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
            )
            handler.setFormatter(logging.Formatter(
                "%(asctime)s [%(levelname)s] %(threadName)s %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            ))
            logger.addHandler(handler)
        except Exception:
            try:
                logger.addHandler(logging.NullHandler())
            except Exception:
                pass
        _LOGGER = logger
        return logger


def log_info(msg):
    try:
        setup_logging().info(msg)
    except Exception:
        pass


def log_warning(msg):
    try:
        setup_logging().warning(msg)
    except Exception:
        pass


def log_error(msg, exc_info=False):
    try:
        if exc_info:
            setup_logging().exception(msg)
        else:
            setup_logging().error(msg)
    except Exception:
        pass


def install_excepthook():
    """Log uncaught exceptions and keep the original hook behaviour."""
    if getattr(install_excepthook, "_installed", False):
        return
    install_excepthook._installed = True
    prev = sys.excepthook

    def _hook(exc_type, exc, tb):
        try:
            setup_logging().error("Uncaught exception", exc_info=(exc_type, exc, tb))
        except Exception:
            pass
        try:
            prev(exc_type, exc, tb)
        except Exception:
            pass

    sys.excepthook = _hook


def block_network_if_requested():
    """When VIDTRANS_BLOCK_NET=1, hard-block all outbound sockets (offline proof)."""
    if os.environ.get("VIDTRANS_BLOCK_NET") != "1":
        return

    def _blocked(*args, **kwargs):
        raise OSError("Network access blocked by VIDTRANS_BLOCK_NET=1 (offline mode)")

    try:
        socket.socket.connect = _blocked
        socket.socket.connect_ex = _blocked
        socket.create_connection = _blocked
        socket.getaddrinfo = _blocked
        log_info("Network access blocked for verification (VIDTRANS_BLOCK_NET=1)")
    except Exception:
        log_warning("Could not install network block", exc_info=True)


# ===========================================================================
# Errors
# ===========================================================================
class VidTransError(Exception):
    pass


class NoAudioError(VidTransError):
    pass


class ModelLoadError(VidTransError):
    pass


# ===========================================================================
# Text utilities, protection, quality guards
# ===========================================================================
_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_LATIN_RE = re.compile(r"[A-Za-z\u00C0-\u024F]")
_WS_RE = re.compile(r"[ \t\u00A0\u1680\u2000-\u200A\u202F\u205F\u3000]+")
_CTRL_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F\u200B\u2060\uFEFF]")


def normalize_text(text) -> str:
    if text is None:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    text = str(text)
    try:
        text = unicodedata.normalize("NFC", text)
    except Exception:
        pass
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CTRL_RE.sub("", text)
    lines = [_WS_RE.sub(" ", ln).strip() for ln in text.split("\n")]
    return " ".join(ln for ln in lines if ln).strip()


def count_arabic(text):
    return len(_ARABIC_RE.findall(text or ""))


def count_latin(text):
    return len(_LATIN_RE.findall(text or ""))


def detect_text_language(text):
    """Lightweight offline language/script heuristic used for skip decisions."""
    t = text or ""
    ar = count_arabic(t)
    la = count_latin(t)
    if ar == 0 and la == 0:
        return "unknown"
    if ar >= la:
        return "ar"
    return "en"


def has_arabic(text):
    return count_arabic(text) > 0


def _strip_placeholders(text):
    return re.sub(r"\[\d+\]", " ", text or "")


_RE_SPLIT_SENT = re.compile(r"(?<=[.!?؟।。！？])\s+")


def split_sentences(text):
    parts = [p.strip() for p in _RE_SPLIT_SENT.split((text or "").strip()) if p and p.strip()]
    return parts or ([text.strip()] if (text or "").strip() else [])


class Protector:
    """Protects URLs, e-mails, code, inline tags, timestamps and numbers.

    Protected spans are replaced by numeric bracket placeholders such as [9001]
    that the offline en->ar model reliably preserves, then restored verbatim.
    """

    _PATTERNS = [
        ("codeblock", re.compile(r"```.*?```", re.S)),
        ("inlinecode", re.compile(r"`[^`\n]+`")),
        ("url", re.compile(r"(?:https?|ftp)://[^\s<>\"']+|www\.[^\s<>\"']+", re.I)),
        ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
        ("tag", re.compile(r"</?[A-Za-z][A-Za-z0-9:_\-]*(?:\s+[^<>]*?)?/?>")),
        ("timecode", re.compile(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?(?!\d)")),
        ("date", re.compile(r"(?<!\d)\d{4}[-/]\d{1,2}[-/]\d{1,2}(?!\d)")),
        ("number", re.compile(
            r"(?<![\w\[])(?:[$€£¥]\s?)?[+\-]?\d+(?:[.,:/]\d+)*(?:\s?%)?(?![\w\]])"
        )),
    ]
    _URL_TRAILING = ".,;:!?)]}\"'"

    def __init__(self):
        self._counter = 9000

    def _next_token(self, text, used):
        while True:
            self._counter += 1
            tok = "[%d]" % self._counter
            if tok not in text and tok not in used:
                return tok
            if self._counter > 999999:
                self._counter = 9000

    def protect(self, text):
        """Return (protected_text, spans) where spans is {token: original_text}."""
        src = text or ""
        occupied = [False] * len(src)

        def _scan(name, pat):
            for m in pat.finditer(src):
                s, e = m.span()
                val = m.group(0)
                if name == "url":
                    # keep sentence punctuation outside the protected URL
                    while val and val[-1] in self._URL_TRAILING:
                        val = val[:-1]
                        e -= 1
                if s >= e:
                    continue
                if any(occupied[s:e]):
                    continue
                for i in range(s, e):
                    occupied[i] = True
                yield s, e, val

        found = []
        for name, pat in self._PATTERNS:
            # Pattern matching runs on the original src so placeholders cannot
            # interfere; occupied spans prevent overlaps.
            for s, e, val in _scan(name, pat):
                found.append((s, e, val))

        if not found:
            return src, {}
        found.sort(key=lambda x: x[0])
        # drop any residual overlap (higher priority patterns were listed first)
        cleaned = []
        last_end = -1
        for s, e, val in found:
            if s < last_end:
                continue
            cleaned.append((s, e, val))
            last_end = e
        out = []
        spans = {}
        used = set()
        pos = 0
        for s, e, val in cleaned:
            if s > pos:
                out.append(src[pos:s])
            tok = self._next_token(src, used)
            used.add(tok)
            spans[tok] = val
            # Pad placeholders so the MT model sees them as separate tokens
            out.append(" " + tok + " ")
            pos = e
        if pos < len(src):
            out.append(src[pos:])
        return re.sub(r"[ \t]{2,}", " ", "".join(out)).strip(), spans

    @staticmethod
    def restore(translated, spans):
        """Restore tokens; any token lost by MT is appended so data is never lost."""
        if not spans:
            return translated or ""
        out = translated or ""
        missing = []
        for tok, val in spans.items():
            if tok in out:
                out = out.replace(tok, val)
            else:
                missing.append(val)
        if missing:
            out = (out.strip() + " " + " ".join(missing)).strip()
        # remove padding introduced *inside* code/tags by placeholder protection
        try:
            out = re.sub(r"(<[A-Za-z][^<>]*>)\s+", r"\1", out)
            out = re.sub(r"\s+(</[A-Za-z][^<>]*>)", r"\1", out)
            out = re.sub(r"`\s+([^`\n]+?)\s+`", r"`\1`", out)
            # keep readable spacing when inline code/tags sit next to Arabic words
            out = re.sub(r"([\u0600-\u06FF])(`[^`\n]+`)", r"\1 \2", out)
            out = re.sub(r"(`[^`\n]+`)([\u0600-\u06FF])", r"\1 \2", out)
            out = re.sub(r"(</[A-Za-z][^<>]*>)([\u0600-\u06FF])", r"\1 \2", out)
            out = re.sub(r"([\u0600-\u06FF])(<[A-Za-z][^<>]*>)", r"\1 \2", out)
        except Exception:
            pass
        return out


def _fix_spacing_and_punct(text):
    t = normalize_text(text)
    # no space before punctuation
    t = re.sub(r"\s+([.,!?;:%،؛؟])", r"\1", t)
    t = re.sub(r"([،؛؟])(?=[^\s،؛؟.,!?])", r"\1 ", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()


def _restore_terminal_punctuation(src, dst):
    src = (src or "").strip()
    dst = (dst or "").strip()
    if not src or not dst:
        return dst
    last = src[-1]
    map_to = {".": ".", "!": "!", "?": "؟", "؟": "؟", "…": "…", ":": ":", ";": "؛", "،": "،", ",": "،"}
    if last in map_to and dst[-1] not in ".!?؟…:;,،؛":
        if has_arabic(dst) and last in ",;?":
            dst = dst + map_to[last]
        elif last in ".!?":
            dst = dst + ("؟" if (last == "?" and has_arabic(dst)) else last)
        elif last in ";,":
            dst = dst + map_to[last]
    # convert trailing ASCII question mark of Arabic output
    if has_arabic(dst) and dst.endswith("?"):
        dst = dst[:-1] + "؟"
    return dst


_RE_REPEAT_PHRASE = re.compile(
    r"(?<!\w)(\b[\w\u0600-\u06FF]+(?:\s+\b[\w\u0600-\u06FF]+\b){0,3})(?:\s+\1){2,}",
    re.I | re.U,
)
_RE_CHAR_RUN = re.compile(r"(.)\1{29,}")


def is_degenerate_translation(source, output):
    """Detect empty output, runaway length and repetition/loop hallucinations."""
    if output is None:
        return True
    s = output.strip()
    if not s:
        return True
    src_len = max(1, len(source or ""))
    if len(s) > max(400, src_len * 8):
        return True
    if _RE_CHAR_RUN.search(s):
        return True
    if _RE_REPEAT_PHRASE.search(s):
        return True
    words = re.findall(r"[\w\u0600-\u06FF]+", s)
    if len(words) >= 12:
        uniq = len(set(w.lower() for w in words))
        if uniq / float(len(words)) < 0.25:
            return True
    return False


def squash_repetitions(text):
    """Remove simple repeated phrase loops from a fallback translation."""
    t = text or ""
    prev = None
    for _ in range(8):
        if t == prev:
            break
        prev = t
        t = _RE_REPEAT_PHRASE.sub(r"\1", t)
    t = _RE_CHAR_RUN.sub(r"\1\1\1", t)
    return _fix_spacing_and_punct(t)


# ===========================================================================
# Glossary
# ===========================================================================
class Glossary:
    def __init__(self, mapping=None):
        self.mapping = {}
        if mapping:
            for k, v in mapping.items():
                self.add(k, v)
        self._rebuild()

    def add(self, term, target):
        try:
            term = normalize_text(term)
            target = normalize_text(target)
        except Exception:
            return
        if term and target and term.lower() != target.lower():
            self.mapping[term] = target
            self._rebuild()

    def _rebuild(self):
        # longest terms first so "IPv4" wins over "IP"
        self.terms = sorted(self.mapping.keys(), key=lambda x: (-len(x), x))
        if self.terms:
            parts = [r"(?<![A-Za-z0-9_])" + re.escape(t) + r"(?![A-Za-z0-9_])" for t in self.terms]
            self._re = re.compile("|".join(parts), re.IGNORECASE)
        else:
            self._re = None
        self._by_lower = {t.lower(): (t, self.mapping[t]) for t in self.terms}

    def __len__(self):
        return len(self.mapping)

    def find(self, text):
        """Return ordered non-overlapping matches [(start, end, term, target)]."""
        if not self._re or not text:
            return []
        out = []
        for m in self._re.finditer(text):
            key = m.group(0).lower()
            pair = self._by_lower.get(key)
            if pair:
                out.append((m.start(), m.end(), pair[0], pair[1]))
        return out

    @staticmethod
    def _replace_term(text, term, target):
        pat = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])", re.IGNORECASE)
        return pat.sub(lambda _m: target, text)


def load_glossary(base_dir=None, extra_path=None) -> Glossary:
    """Build glossary from built-in terms plus local JSON/CSV files.

    Supported (no UI controls): env VIDTRANS_GLOSSARY or files named
    glossary.json / glossary.csv next to the app or in %LOCALAPPDATA%\\VidTrans.
    JSON: {"API": "..."} or [{"source": "...", "target": "..."}] or [["API","..."]].
    CSV : two columns  source,target  (optional header row).
    """
    g = Glossary(DEFAULT_TECH_GLOSSARY)
    base = Path(base_dir) if base_dir else get_base_path()
    local = get_local_app_dir()
    candidates = []
    if extra_path:
        p = Path(extra_path)
        if p.is_dir():
            candidates += sorted(p.glob("*.json")) + sorted(p.glob("*.csv"))
        else:
            candidates.append(p)
    env_path = os.environ.get("VIDTRANS_GLOSSARY")
    if env_path:
        ep = Path(env_path)
        if ep.is_dir():
            candidates += sorted(ep.glob("*.json")) + sorted(ep.glob("*.csv"))
        else:
            candidates.append(ep)
    for d in (local, base):
        candidates += [d / "glossary.json", d / "glossary.csv"]

    seen = set()
    loaded = 0
    for f in candidates:
        try:
            key = str(f).lower()
            if key in seen or not f.is_file():
                continue
            seen.add(key)
            ext = f.suffix.lower()
            if ext == ".json":
                with open(f, "r", encoding="utf-8-sig") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    for k, v in data.items():
                        g.add(k, v)
                        loaded += 1
                elif isinstance(data, list):
                    for row in data:
                        if isinstance(row, dict):
                            s = row.get("source") or row.get("term") or row.get("from") or row.get("en")
                            t = row.get("target") or row.get("translation") or row.get("to") or row.get("ar")
                            if s and t:
                                g.add(s, t)
                                loaded += 1
                        elif isinstance(row, (list, tuple)) and len(row) >= 2:
                            g.add(row[0], row[1])
                            loaded += 1
            elif ext == ".csv":
                with open(f, "r", encoding="utf-8-sig", newline="") as fh:
                    for i, row in enumerate(csv.reader(fh)):
                        if not row or len(row) < 2:
                            continue
                        s, t = row[0].strip(), row[1].strip()
                        if i == 0 and s.lower() in ("source", "term", "from", "english", "en"):
                            continue
                        if s and t:
                            g.add(s, t)
                            loaded += 1
            log_info("Glossary loaded from %s (%d entries)" % (f, loaded))
        except Exception:
            log_warning("Failed to load glossary file %s" % f, exc_info=True)
    return g


# ===========================================================================
# Translation engine (Argos Translate, offline)
# ===========================================================================
def patch_stanza():
    """Disable Stanza downloads and replace its Pipeline with a local dummy.

    The bundled en_ar package contains Stanza resources; replacing the pipeline
    keeps sentence splitting deterministic and 100% offline.
    """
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
        return True
    except ImportError:
        return False


class TranslationEngine:
    """Holds the Argos translation model and implements quality safeguards."""

    def __init__(self, glossary=None):
        self._lock = threading.RLock()
        self._cache = OrderedDict()
        self._cache_lock = threading.Lock()
        self.glossary = glossary if glossary is not None else load_glossary()
        self._translation = None
        self._pkg_translation = None
        self._ready = False
        self._warm = False
        self.stats = {"segments": 0, "cache_hits": 0, "mt_calls": 0, "skipped_target_lang": 0,
                      "degenerate_fallbacks": 0, "glossary_compositions": 0, "batch_calls": 0}

    # -- setup ------------------------------------------------------------
    def initialize(self):
        with self._lock:
            if self._ready:
                return
            pkgs = get_argos_packages_dir()
            if not (pkgs / "en_ar").is_dir():
                raise ModelLoadError("نموذج en_ar غير موجود في:\n%s" % pkgs)
            os.environ["ARGOS_PACKAGES_DIR"] = str(pkgs)
            patch_stanza()
            import argostranslate.settings as argos_settings
            argos_settings.package_data_dir = pkgs
            argos_settings.package_dirs = [pkgs]
            try:
                argos_settings.packages_dir = pkgs  # older/newer argos compatibility
            except Exception:
                pass
            import argostranslate.package as apkg
            import argostranslate.translate as at
            try:
                apkg.settings.package_dirs = [pkgs]
                apkg.settings.package_data_dir = pkgs
            except Exception:
                pass
            # settings may have been imported before env was set -> refresh caches
            try:
                at.get_installed_languages.cache_clear()
            except Exception:
                pass
            installed = apkg.get_installed_packages()
            if not any(getattr(p, "from_code", None) == "en" and getattr(p, "to_code", None) == "ar" for p in installed):
                raise ModelLoadError("نموذج en_ar غير مثبت في Argos")
            self._at = at
            self._apkg = apkg
            self._translation = at.get_translation_from_codes("en", "ar")
            self._pkg_translation = self._unwrap_translation(self._translation)
            self._ready = True
            log_info("Argos engine ready (packages=%s, glossary=%d terms)" % (pkgs, len(self.glossary)))

    @staticmethod
    def _unwrap_translation(tr):
        seen = 0
        while tr is not None and hasattr(tr, "underlying") and getattr(tr, "translator", None) is None:
            tr = tr.underlying
            seen += 1
            if seen > 5:
                break
        return tr

    def _ensure_warm(self):
        """Force lazy CTranslate2 translator instantiation once (reused afterwards)."""
        if self._warm:
            return
        with self._lock:
            if self._warm:
                return
            # First real call makes PackageTranslation create its ctranslate2 Translator.
            self._translation.translate("Hello")
            self._pkg_translation = self._unwrap_translation(self._translation)
            self._warm = True
            self.stats["mt_calls"] += 1
            log_info("Argos translator warmed up")

    # -- raw MT -----------------------------------------------------------
    def _raw_translate_single(self, text):
        if not text or not text.strip():
            return ""
        with self._lock:
            try:
                out = self._translation.translate(text)
                self.stats["mt_calls"] += 1
                return out or ""
            except Exception:
                log_warning("Single translation failed for %r" % (text[:80],), exc_info=True)
                return ""

    def _raw_translate_batch(self, texts):
        if not texts:
            return []
        self._ensure_warm()
        results = [""] * len(texts)
        try:
            pt = self._pkg_translation
            pkg = getattr(pt, "pkg", None)
            translator = getattr(pt, "translator", None)
            if pkg is None or translator is None:
                raise RuntimeError("Translator not initialized")
            tokenized = []
            valid_idx = []
            for i, t in enumerate(texts):
                if not (t or "").strip():
                    results[i] = ""
                    continue
                toks = pkg.tokenizer.encode(t)
                if not toks:
                    continue
                tokenized.append(toks)
                valid_idx.append(i)
            if not tokenized:
                return results
            import argostranslate.settings as argos_settings
            target_prefix = None
            if getattr(pkg, "target_prefix", "") != "":
                target_prefix = [[pkg.target_prefix]] * len(tokenized)
            with self._lock:
                translated_batches = translator.translate_batch(
                    tokenized,
                    target_prefix=target_prefix,
                    replace_unknowns=True,
                    max_batch_size=argos_settings.batch_size,
                    batch_type="tokens",
                    beam_size=argos_settings.beam_size,
                    num_hypotheses=1,
                    length_penalty=0.2,
                    return_scores=True,
                )
                self.stats["batch_calls"] += 1
                self.stats["mt_calls"] += len(tokenized)
            for i, tb in zip(valid_idx, translated_batches):
                try:
                    tokens = tb.hypotheses[0]
                    value = pkg.tokenizer.decode(tokens)
                    if getattr(pkg, "target_prefix", "") != "" and value.startswith(pkg.target_prefix):
                        value = value[len(pkg.target_prefix):]
                    if value.startswith(" "):
                        value = value[1:]
                    results[i] = value or ""
                except Exception:
                    log_warning("Failed decoding batch item %d" % i, exc_info=True)
                    results[i] = ""
            return results
        except Exception:
            log_warning("Batch translation failed; falling back to sequential mode", exc_info=True)
            return [self._raw_translate_single(t) for t in texts]

    # -- cache ------------------------------------------------------------
    @staticmethod
    def _cache_key(src_lang, text):
        return "%s>ar|%s" % (src_lang, text)

    def _cache_get(self, key):
        with self._cache_lock:
            val = self._cache.get(key)
            if val is not None:
                self._cache.move_to_end(key)
            return val

    def _cache_put(self, key, val):
        with self._cache_lock:
            self._cache[key] = val
            self._cache.move_to_end(key)
            while len(self._cache) > TRANSLATION_CACHE_MAX:
                self._cache.popitem(last=False)

    # -- glossary enforcement --------------------------------------------
    def _compose_with_glossary(self, protected_src, translated):
        """Translate fragments around glossary terms and splice target terms verbatim.

        Both input and result still contain protection placeholders; the caller
        restores protected spans afterwards.
        """
        matches = self.glossary.find(protected_src)
        if not matches:
            return translated
        pieces = []
        pos = 0
        for s, e, term, target in matches:
            if s > pos:
                pieces.append(("text", protected_src[pos:s]))
            pieces.append(("term", target))
            pos = e
        if pos < len(protected_src):
            pieces.append(("text", protected_src[pos:]))
        frag_indices = [i for i, p in enumerate(pieces) if p[0] == "text" and p[1].strip()]
        frag_texts = [pieces[i][1].strip() for i in frag_indices]
        # Fragments are short sentence pieces; translate without recursion.
        frag_out = self._raw_translate_batch(frag_texts) if frag_texts else []
        frag_map = {idx: (frag_out[k] or "").strip() for k, idx in enumerate(frag_indices)}
        # Retry fragments that came back without any Arabic (e.g. unknown-token copies)
        for k, idx in enumerate(frag_indices):
            raw_txt = frag_texts[k]
            cur = frag_map.get(idx, "")
            if raw_txt and count_latin(raw_txt) > 0 and not has_arabic(cur):
                low_txt = raw_txt.lower()
                # standalone English articles carry no meaning once terms are spliced
                if re.sub(r"[^a-z]", "", low_txt) in ("the", "a", "an"):
                    frag_map[idx] = ""
                    continue
                retry = self._raw_translate_single(low_txt)
                if retry and has_arabic(retry) and not is_degenerate_translation(raw_txt, retry):
                    frag_map[idx] = retry.strip()
        parts = []
        for idx, (kind, val) in enumerate(pieces):
            if kind == "term":
                parts.append(val)
            else:
                txt = frag_map.get(idx, "")
                raw = val.strip()
                if not raw:
                    continue
                if not txt:
                    # punctuation-only fragment (or failed tiny fragment): keep non-Latin punctuation
                    if not re.search(r"[A-Za-z\u00C0-\u024F]", raw):
                        txt = raw
                if txt:
                    parts.append(txt)
        composed = _fix_spacing_and_punct(" ".join(p for p in parts if p))
        missing = [(term, target) for _s, _e, term, target in matches if target not in composed]
        self.stats["glossary_compositions"] += 1
        if not missing and composed:
            return composed
        # guaranteed compliance: append explicit mapping for any still-missing term
        extra = " ".join("(%s: %s)" % (t, tgt) for t, tgt in missing)
        return (translated.rstrip() + " " + extra).strip()

    def _apply_glossary(self, protected_src, protected_translated, allow_compose=True):
        """Apply glossary post-processing and (if needed) fragment composition.

        Operates on placeholder-protected text so URLs/numbers stay intact.
        """
        if not self.glossary or not protected_src or not protected_translated:
            return protected_translated
        matches = self.glossary.find(protected_src)
        if not matches:
            return protected_translated
        out = protected_translated
        missing = []
        for _s, _e, term, target in matches:
            if target in out:
                continue
            replaced = Glossary._replace_term(out, term, target)
            if replaced != out and target in replaced:
                out = replaced
                continue
            missing.append((term, target))
        if missing:
            if allow_compose:
                try:
                    composed = self._compose_with_glossary(protected_src, out)
                    if composed:
                        return composed
                except Exception:
                    log_warning("Glossary composition failed", exc_info=True)
            # guaranteed fallback: append explicit term mapping
            extra = " ".join("(%s: %s)" % (t, tgt) for t, tgt in missing)
            out = (out.rstrip() + " " + extra).strip()
        return out

    # -- public translation API ------------------------------------------
    def _postprocess_one(self, original, protected, raw, spans):
        """Quality safeguards applied to one translated segment.

        Inputs `protected` and `raw` still contain numeric bracket placeholders.
        Returns the final, fully restored translation.
        """
        src_for_quality = _strip_placeholders(protected)
        out = raw or ""
        if is_degenerate_translation(src_for_quality, _strip_placeholders(out)):
            self.stats["degenerate_fallbacks"] += 1
            log_warning("Degenerate translation detected (len src=%d out=%d) -> fallback" %
                        (len(protected), len(out)))
            # Fallback 1: translate sentence by sentence and pick non-degenerate
            sents = split_sentences(protected)
            fixed_parts = []
            if len(sents) > 1:
                for s in sents:
                    r = self._raw_translate_single(s)
                    if is_degenerate_translation(_strip_placeholders(s), _strip_placeholders(r)):
                        r = s
                    fixed_parts.append(r.strip())
                out = " ".join(p for p in fixed_parts if p)
            else:
                out = out.strip()
            if is_degenerate_translation(src_for_quality, _strip_placeholders(out)):
                out = squash_repetitions(out)
            if is_degenerate_translation(src_for_quality, _strip_placeholders(out)):
                # last resort: try lowercased source (avoids unknown-token copy loops)
                retry = self._raw_translate_single(protected.lower())
                if not is_degenerate_translation(src_for_quality, _strip_placeholders(retry)):
                    out = retry
                else:
                    out = ""
        # Untranslated-copy safeguard: if the offline model returned no Arabic
        # at all (often caused by uppercase unknown tokens around placeholders),
        # retry once with a lowercased source.
        src_plain = _strip_placeholders(protected).strip()
        out_plain = _strip_placeholders(out).strip()
        if (src_plain and not has_arabic(out_plain)
                and count_latin(src_plain) > 0
                and detect_text_language(src_plain) != "ar"):
            retry = self._raw_translate_single(protected.lower())
            if (retry and has_arabic(retry)
                    and not is_degenerate_translation(src_plain, _strip_placeholders(retry))):
                out = retry
            elif (retry and not out_plain
                  and not is_degenerate_translation(src_plain, _strip_placeholders(retry))):
                out = retry

        # Light punctuation/spacing cleanup on protected translation
        out = _fix_spacing_and_punct(out)
        # Glossary post-processing / constrained composition (protected text)
        out = self._apply_glossary(protected, out, allow_compose=True)
        # Restore protected URLs/code/numbers/tags verbatim
        out = Protector.restore(out, spans) if spans else out
        out = _fix_spacing_and_punct(out)
        out = _restore_terminal_punctuation(original, out)
        return out

    def translate_segments(self, texts, src_lang="en", progress_cb=None):
        """Translate a list of subtitle segments, preserving order and boundaries.

        - skips segments already in the target language (Arabic)
        - protects URLs/code/numbers/tags and restores them
        - batches cache-misses into one CTranslate2 call (reused instance)
        - guards against loops/repetition/length blow-ups
        - enforces local glossary (JSON/CSV) consistently
        """
        self.initialize()
        n = len(texts)
        results = [None] * n
        if n == 0:
            return results
        self.stats["segments"] += n

        prepared = []
        to_translate = []   # (index, original_normalized, protected, spans, cache_key)
        for i, raw_text in enumerate(texts):
            original = normalize_text(raw_text)
            if not original:
                results[i] = ""
                continue
            # Skip segments already in target language (Arabic)
            if detect_text_language(original) == "ar" or src_lang == "ar":
                results[i] = original
                self.stats["skipped_target_lang"] += 1
                continue
            prot = Protector()
            protected, spans = prot.protect(original)
            prepared.append((i, original, protected, spans))
            key = self._cache_key(src_lang, original)
            cached = self._cache_get(key)
            if cached is not None:
                results[i] = cached
                self.stats["cache_hits"] += 1
            else:
                to_translate.append((i, original, protected, spans, key))

        if to_translate:
            protected_texts = [x[2] for x in to_translate]
            batch_out = None
            # Use real batch call when a handful or more distinct segments exist,
            # otherwise single calls (same engine; both paths cached).
            try:
                if len(protected_texts) >= 2:
                    batch_out = self._raw_translate_batch(protected_texts)
                else:
                    batch_out = [self._raw_translate_single(protected_texts[0])]
            except Exception:
                log_warning("Translation batch error; sequential fallback", exc_info=True)
                batch_out = None
            for k, (i, original, protected, spans, key) in enumerate(to_translate):
                raw = batch_out[k] if batch_out is not None else self._raw_translate_single(protected)
                try:
                    final = self._postprocess_one(original, protected, raw, spans)
                except Exception:
                    log_warning("Post-processing failed for segment %d" % i, exc_info=True)
                    final = Protector.restore(raw or original, spans)
                if not final or not final.strip():
                    final = original
                results[i] = final
                self._cache_put(key, final)
            if progress_cb:
                try:
                    progress_cb(100, 100)
                except Exception:
                    pass
        return [r if r is not None else "" for r in results]

    def translate_text(self, text, src_lang="en"):
        return self.translate_segments([text], src_lang=src_lang)[0]


# ===========================================================================
# Media pipeline helpers
# ===========================================================================
def _decode(b):
    if b is None:
        return ""
    if isinstance(b, str):
        return b
    return b.decode("utf-8", errors="replace")


class MediaError(VidTransError):
    pass


def run_subprocess(cmd, timeout=None, log_stderr=True):
    """Run a subprocess safely with stdin closed and captured output."""
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except FileNotFoundError as exc:
        raise MediaError("الأداة غير موجودة: %s" % cmd[0]) from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError("انتهت مهلة العملية: %s" % cmd[0]) from exc
    except Exception as exc:
        raise MediaError("فشل تشغيل الأداة %s: %s" % (cmd[0], exc)) from exc
    return proc


def _probe_via_ffmpeg(path):
    """Fallback media probe using ffmpeg's banner output (no ffprobe binary needed)."""
    info = {"duration": 0.0, "has_audio": False, "has_video": False}
    try:
        ffmpeg = get_ffmpeg_path()
        proc = run_subprocess([ffmpeg, "-nostdin", "-hide_banner", "-i", str(path)], timeout=60)
        text = _decode(proc.stderr)
        info["has_audio"] = bool(re.search(r"Stream #\d+:\d+[^\n]*?: Audio:", text))
        info["has_video"] = bool(re.search(r"Stream #\d+:\d+[^\n]*?: Video:", text))
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
        if m:
            info["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        return info
    except Exception:
        log_warning("ffmpeg fallback probe failed", exc_info=True)
        return info


def probe_media(path):
    """Return {'duration': float, 'has_audio': bool, 'has_video': bool}.

    Uses the bundled ffprobe when present; otherwise falls back to parsing the
    bundled ffmpeg banner (keeps the single-file build ~230 MB smaller).
    """
    ffprobe = get_ffprobe_path()
    have_ffprobe = os.path.isfile(ffprobe) or bool(shutil.which(ffprobe))
    if have_ffprobe:
        cmd = [ffprobe, "-v", "error", "-show_entries",
               "format=duration:stream=codec_type,codec_name,duration", "-of", "json", str(path)]
        try:
            proc = run_subprocess(cmd, timeout=60)
            if proc.returncode == 0:
                data = json.loads(_decode(proc.stdout) or "{}")
                streams = data.get("streams") or []
                has_audio = any(s.get("codec_type") == "audio" for s in streams)
                has_video = any(s.get("codec_type") == "video" for s in streams)
                duration = 0.0
                try:
                    duration = float((data.get("format") or {}).get("duration") or 0.0)
                except Exception:
                    duration = 0.0
                if duration <= 0:
                    for s in streams:
                        if s.get("codec_type") == "audio":
                            try:
                                duration = float(s.get("duration") or 0.0)
                                if duration > 0:
                                    break
                            except Exception:
                                pass
                if duration > 0 or has_audio or has_video:
                    return {"duration": duration, "has_audio": has_audio, "has_video": has_video}
            else:
                log_warning("ffprobe returncode=%s stderr=%s" % (proc.returncode, _decode(proc.stderr)[-500:]))
        except Exception:
            log_warning("ffprobe failed; falling back to ffmpeg probe", exc_info=True)
    return _probe_via_ffmpeg(path)


def format_srt_time(seconds):
    try:
        seconds = max(0.0, float(seconds))
    except Exception:
        seconds = 0.0
    total_ms = int(round(seconds * 1000))
    hours, rem = divmod(total_ms, 3600000)
    minutes, rem = divmod(rem, 60000)
    secs, millis = divmod(rem, 1000)
    return "%02d:%02d:%02d,%03d" % (hours, minutes, secs, millis)


def write_srt(segments, path):
    """Write segments [{start,end,translated}] to UTF-8 SRT atomically enough."""
    path = str(path)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
            for i, seg in enumerate(segments, start=1):
                f.write("%d\n" % i)
                f.write("%s --> %s\n" % (format_srt_time(seg.get("start", 0)), format_srt_time(seg.get("end", 0))))
                text = str(seg.get("translated", "") or "").replace("\r\n", "\n").replace("\r", "\n")
                f.write(text.strip() + "\n\n")
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


# ===========================================================================
# Audio analysis / lightweight vocal isolation
# ===========================================================================
def _frame_rms_stats(stereo_path, sr, hop_s=0.1):
    """Streaming frame-wise RMS of mid/side for music detection (low RAM)."""
    import numpy as np
    import soundfile as sf

    hop = max(1, int(sr * hop_s))
    mids, sides = [], []
    with sf.SoundFile(str(stereo_path)) as f:
        block_frames = hop * 300  # 30 seconds worth of hops
        while True:
            x = f.read(block_frames, dtype="float32", always_2d=True)
            if x is None or x.shape[0] < hop:
                break
            usable = (x.shape[0] // hop) * hop
            xr = x[:usable].reshape(-1, hop, 2)
            m = 0.5 * (xr[:, :, 0] + xr[:, :, 1])
            s = 0.5 * (xr[:, :, 0] - xr[:, :, 1])
            mids.append(np.sqrt(np.mean(m * m, axis=1)).astype("float32"))
            sides.append(np.sqrt(np.mean(s * s, axis=1)).astype("float32"))
    if mids:
        mid_env = np.concatenate(mids)
        side_env = np.concatenate(sides)
    else:
        mid_env = np.zeros(0, dtype="float32")
        side_env = np.zeros(0, dtype="float32")
    return mid_env, side_env


def _write_mono_mix(stereo_path, out_path):
    """Stream stereo float WAV -> mono float WAV (mid = (L+R)/2)."""
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(str(stereo_path)) as fin, sf.SoundFile(
        str(out_path), "w", samplerate=fin.samplerate, channels=1, subtype="FLOAT"
    ) as fout:
        while True:
            x = fin.read(65536, dtype="float32", always_2d=True)
            if x is None or len(x) == 0:
                break
            fout.write((0.5 * (x[:, 0] + x[:, 1])).astype("float32"))


def _isolate_vocals_spectral(stereo_path, out_path):
    """Lightweight offline center-channel vocal isolation (spectral masking).

    Processes the file in overlapping blocks so memory stays bounded.  Center
    coherent content (vocals/dialogue) is kept while side-panned music is
    attenuated with a soft mask:  mask = clip(1 - 1.4 * |S| / |M|, 0, 1).
    """
    import numpy as np
    import soundfile as sf
    from scipy import signal
    from scipy.ndimage import uniform_filter

    with sf.SoundFile(str(stereo_path)) as fin:
        sr = fin.samplerate
        total = len(fin)
        block = int(SEPARATION_BLOCK_SECONDS * sr)
        overlap = int(SEPARATION_OVERLAP_SECONDS * sr)
        nperseg = 1024
        noverlap = 768
        prev_tail = None
        fade = np.linspace(0.0, 1.0, overlap, dtype="float32") if overlap > 0 else None
        with sf.SoundFile(str(out_path), "w", samplerate=sr, channels=1, subtype="FLOAT") as fout:
            pos = 0
            while pos < total:
                fin.seek(pos)
                read_len = min(total - pos, block + overlap)
                x = fin.read(read_len, dtype="float32", always_2d=True)
                if x is None or len(x) == 0:
                    break
                L = x[:, 0]
                R = x[:, 1]
                if len(L) < nperseg:
                    proc = (0.5 * (L + R)).astype("float32")
                else:
                    _, _, ZL = signal.stft(L, fs=sr, nperseg=nperseg, noverlap=noverlap)
                    _, _, ZR = signal.stft(R, fs=sr, nperseg=nperseg, noverlap=noverlap)
                    ZM = 0.5 * (ZL + ZR)
                    ZS = 0.5 * (ZL - ZR)
                    magM = np.abs(ZM) + 1e-8
                    mask = np.clip(1.0 - 1.4 * (np.abs(ZS) / magM), 0.0, 1.0).astype("float32")
                    mask = uniform_filter(mask, size=(3, 3), mode="nearest")
                    _, y = signal.istft(ZM * mask, fs=sr, nperseg=nperseg, noverlap=noverlap)
                    y = np.asarray(y, dtype="float32")
                    if len(y) < len(L):
                        y = np.pad(y, (0, len(L) - len(y)))
                    proc = y[:len(L)]
                take = min(block, len(proc))
                out_seg = proc[:take].copy()
                if prev_tail is not None and overlap > 0:
                    ov = min(overlap, len(out_seg), len(prev_tail))
                    if ov > 0:
                        out_seg[:ov] = prev_tail[:ov] * (1.0 - fade[:ov]) + out_seg[:ov] * fade[:ov]
                fout.write(out_seg)
                prev_tail = proc[block:block + overlap].copy() if len(proc) > block else None
                pos += block
                if read_len < block + overlap and pos >= total:
                    break
    return True


def extract_and_prepare_audio(video_path, workspace: Path, log_cb=None) -> dict:
    """Extract 16k stereo audio, analyze it and prepare STT audio.

    Returns metadata dict with paths, duration, envelopes and separation mode.
    """
    ffmpeg = get_ffmpeg_path()
    stereo_path = workspace / "audio_stereo.wav"
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(video_path), "-vn", "-map", "0:a:0", "-ac", "2", "-ar", str(AUDIO_SR),
           "-c:a", "pcm_f32le", str(stereo_path)]
    proc = run_subprocess(cmd)
    if proc.returncode != 0 or not stereo_path.exists() or stereo_path.stat().st_size < 1024:
        err = _decode(proc.stderr)[-800:]
        raise MediaError("فشل استخراج الصوت من الفيديو: %s" % err.strip())

    import soundfile as sf
    info = sf.info(str(stereo_path))
    sr = info.samplerate
    frames = info.frames
    duration = frames / float(sr) if sr else 0.0
    if frames <= 0:
        raise NoAudioError("الفيديو لا يحتوي على صوت صالح.")

    mid_env, side_env = _frame_rms_stats(stereo_path, sr)
    import numpy as np
    mid_e = float(np.sum(mid_env.astype("float64") ** 2))
    side_e = float(np.sum(side_env.astype("float64") ** 2))
    side_ratio = side_e / (mid_e + 1e-12)
    music_stereo = side_ratio > MUSIC_SIDE_RATIO_THRESHOLD and mid_e > 1e-9

    mix_path = workspace / "audio_mix_mono.wav"
    _write_mono_mix(stereo_path, mix_path)
    stt_path = mix_path
    mode = "original_mix"
    vocals_path = None
    if music_stereo:
        if log_cb:
            try:
                log_cb("🎵 تم اكتشاف موسيقى في الخلفية — عزل الأصوات...")
            except Exception:
                pass
        log_info("Stereo music detected (side/mid ratio=%.4f); applying spectral vocal isolation" % side_ratio)
        vocals_path = workspace / "audio_vocals.wav"
        try:
            _isolate_vocals_spectral(stereo_path, vocals_path)
            if vocals_path.exists() and vocals_path.stat().st_size > 1024:
                stt_path = vocals_path
                mode = "spectral_center_vocals"
            else:
                log_warning("Vocal isolation produced no output; using original mix")
        except Exception:
            log_warning("Spectral vocal isolation failed; using original mix", exc_info=True)
            mode = "original_mix_fallback"

    return {
        "stereo_path": stereo_path,
        "mix_path": mix_path,
        "stt_path": stt_path,
        "vocals_path": vocals_path,
        "sr": sr,
        "frames": frames,
        "duration": duration,
        "mid_env": mid_env,
        "side_env": side_env,
        "hop_s": 0.1,
        "side_ratio": side_ratio,
        "music_stereo": bool(music_stereo),
        "separation_mode": mode,
    }


# ===========================================================================
# Whisper STT
# ===========================================================================
_MUSIC_ONLY_RE = re.compile(
    r"^[\s\(\)\[\]\{\}♪♫♩♬♭♯#*\-–—.,!?؟:;\"'🎵🎶🎤🎧]*$"
)
_KNOWN_MUSIC_MARKERS = {"[music]", "[applause]", "[laughter]", "(music)", "♪", "♫", "music", "applause", "laughter", "موسيقى"}


def _is_music_marker_text(text):
    low = (text or "").strip().lower()
    if not low:
        return False
    if low in _KNOWN_MUSIC_MARKERS:
        return True
    core = re.sub(r"[\[\]\(\)\s♪♫♩♬🎵🎶.,!?؟\-–—]", "", low)
    if not core:
        return True
    # combinations like "[Music] ♪"
    stripped = re.sub(r"\[(music|applause|laughter|موسيقى)\]|\((music|applause|laughter)\)|[♪♫♩♬🎵🎶\s]", "", low)
    return stripped == ""


def transcribe_chunks(stt_path, sr, duration, whisper_model, music_detected, progress_cb=None):
    """Transcribe STT audio in chunks with music-robust decoding settings.

    Returns list of raw segment dicts: start,end,text,language,no_speech_prob,avg_logprob.
    """
    import numpy as np
    import soundfile as sf

    total_frames = int(round(duration * sr))
    chunk_frames = int(WHISPER_CHUNK_SECONDS * sr)
    n_chunks = max(1, int(math.ceil(total_frames / float(chunk_frames))))
    segments = []
    prev_text_norm = None
    repeat_count = 0
    last_end = -1.0

    with sf.SoundFile(str(stt_path)) as f:
        actual_total = len(f)
        sr = f.samplerate
        total_frames = min(total_frames, actual_total) if total_frames > 0 else actual_total
        chunk_frames = int(WHISPER_CHUNK_SECONDS * sr)
        n_chunks = max(1, int(math.ceil(total_frames / float(chunk_frames))))
        for ci in range(n_chunks):
            chunk_start = ci * chunk_frames
            frames_to_read = min(chunk_frames, total_frames - chunk_start)
            if frames_to_read <= 0:
                break
            f.seek(chunk_start)
            chunk = f.read(frames_to_read, dtype="float32", always_2d=False)
            if chunk.ndim > 1:
                chunk = chunk.mean(axis=1)
            if progress_cb:
                try:
                    progress_cb(ci, n_chunks)
                except Exception:
                    pass
            if len(chunk) == 0:
                continue
            peak = float(np.max(np.abs(chunk))) if len(chunk) else 0.0
            if peak < 1e-4:
                log_info("Chunk %d/%d is silent (peak=%.5f); skipped" % (ci + 1, n_chunks, peak))
                continue
            offset = chunk_start / float(sr)
            common_kw = dict(
                fp16=False,
                verbose=None,
                temperature=(0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
                condition_on_previous_text=False,
                no_speech_threshold=0.6,
                logprob_threshold=-1.0,
                compression_ratio_threshold=2.4,
                word_timestamps=bool(music_detected),
            )
            t0 = time.time()
            try:
                result = whisper_model.transcribe(chunk, language=None, task="transcribe", **common_kw)
            except Exception:
                log_warning("Whisper failed on chunk %d; retrying without word timestamps" % (ci + 1), exc_info=True)
                common_kw["word_timestamps"] = False
                try:
                    result = whisper_model.transcribe(chunk, language=None, task="transcribe", **common_kw)
                except Exception:
                    log_error("Whisper failed on chunk %d; skipping chunk" % (ci + 1), exc_info=True)
                    continue
            lang = result.get("language") or "en"
            lang_eff = lang
            chunks_segments = result.get("segments") or []
            has_text = any((s.get("text") or "").strip() for s in chunks_segments)
            if lang not in ("en", "ar") and has_text:
                # Whisper's offline speech-translation task converts any source
                # language speech into English text; Argos then translates en->ar.
                try:
                    kw2 = dict(common_kw)
                    kw2["word_timestamps"] = False
                    res2 = whisper_model.transcribe(chunk, language=lang, task="translate", **kw2)
                    if res2.get("segments"):
                        result = res2
                        chunks_segments = result.get("segments") or []
                        lang_eff = "en"
                        log_info("Chunk %d: source language '%s' -> transcribed via task=translate to English" % (ci + 1, lang))
                except Exception:
                    log_warning("Whisper translate task failed for lang=%s; keeping original transcription" % lang, exc_info=True)
            log_info("Chunk %d/%d transcribed in %.2fs (language=%s, segments=%d)" %
                     (ci + 1, n_chunks, time.time() - t0, lang, len(chunks_segments)))
            for seg in chunks_segments:
                try:
                    text = normalize_text(seg.get("text", ""))
                    if not text:
                        continue
                    s_start = float(seg.get("start", 0.0)) + offset
                    s_end = float(seg.get("end", s_start)) + offset
                    s_start = max(0.0, min(s_start, duration))
                    s_end = max(s_start, min(s_end, duration))
                    if _is_music_marker_text(text):
                        log_info("Whisper music marker at %.2f-%.2f ignored as speech: %r" % (s_start, s_end, text))
                        continue
                    no_speech = float(seg.get("no_speech_prob", 0.0) or 0.0)
                    avg_logprob = float(seg.get("avg_logprob", 0.0) or 0.0)
                    comp_ratio = float(seg.get("compression_ratio", 0.0) or 0.0)
                    # With music, low-confidence non-speech decodes are usually hallucinated lyrics
                    if music_detected and no_speech > 0.75 and avg_logprob < -0.6:
                        log_info("Skipping low-confidence segment at %.2f-%.2f (no_speech=%.2f, logprob=%.2f)" %
                                 (s_start, s_end, no_speech, avg_logprob))
                        continue
                    if comp_ratio > 2.8:
                        log_info("Skipping high-compression segment at %.2f-%.2f (cr=%.2f)" % (s_start, s_end, comp_ratio))
                        continue
                    norm = re.sub(r"\W+", " ", text.lower(), flags=re.UNICODE).strip()
                    if not norm:
                        continue
                    if norm == prev_text_norm:
                        repeat_count += 1
                    else:
                        repeat_count = 1
                        prev_text_norm = norm
                    # collapse immediate duplicate hallucinations (common on music)
                    if repeat_count >= 2 and abs(s_start - last_end) < 1.5:
                        log_info("Skipping repeated hallucination at %.2f-%.2f: %r" % (s_start, s_end, text[:60]))
                        continue
                    segments.append({
                        "start": s_start,
                        "end": s_end,
                        "text": text,
                        "language": lang_eff,
                        "source_language": lang,
                        "no_speech_prob": no_speech,
                        "avg_logprob": avg_logprob,
                    })
                    last_end = s_end
                except Exception:
                    log_warning("Failed to parse whisper segment", exc_info=True)
            if progress_cb:
                try:
                    progress_cb(ci + 1, n_chunks)
                except Exception:
                    pass
    return segments


def _mean_env(env, hop_s, start, end):
    import numpy as np
    if env is None or len(env) == 0:
        return 0.0
    a = max(0, int(math.floor(max(0.0, start) / hop_s)))
    b = min(len(env), int(math.ceil(max(start, end) / hop_s)))
    if b <= a:
        return 0.0
    return float(np.mean(env[a:b]))


def _local_side_ratio(meta, start, end):
    mid = _mean_env(meta.get("mid_env"), meta.get("hop_s", 0.1), start, end)
    side = _mean_env(meta.get("side_env"), meta.get("hop_s", 0.1), start, end)
    return (side * side) / (mid * mid + 1e-12)


def build_music_and_lyrics_tags(speech_segments, meta):
    """Insert [MUSIC] markers for music-only gaps and [LYRICS] tags for sung/music-covered speech.

    Returns new sorted segment list with original keys: start,end,original,translated,kind,tag.
    Never removes or aborts a speech segment because of music.
    """
    mid_env = meta.get("mid_env")
    side_env = meta.get("side_env")
    hop = meta.get("hop_s", 0.1)
    duration = float(meta.get("duration") or 0.0)
    global_side_ratio = meta.get("side_ratio", 0.0)
    music_stereo = bool(meta.get("music_stereo"))

    # Energy envelope of the original mix (mid+side) for gap checks
    try:
        import numpy as np
        if mid_env is not None and side_env is not None and len(mid_env) == len(side_env):
            total_env = np.sqrt(mid_env.astype("float64") ** 2 + side_env.astype("float64") ** 2)
        else:
            total_env = mid_env
    except Exception:
        total_env = mid_env

    speech = sorted(speech_segments, key=lambda s: (s["start"], s["end"]))
    # Effective music-only gaps between speech segments (word timestamps make boundaries tight)
    gaps = []
    cursor = 0.0
    for seg in speech:
        if seg["start"] - cursor >= MUSIC_MIN_GAP_SECONDS:
            gaps.append((cursor, seg["start"]))
        cursor = max(cursor, seg["end"])
    if duration > 0 and duration - cursor >= MUSIC_MIN_GAP_SECONDS:
        gaps.append((cursor, duration))

    out_segments = []
    music_detected = music_stereo
    gap_evidence = False
    music_gaps = []
    for gs, ge in gaps:
        energy = _mean_env(total_env, hop, gs, ge)
        local_ratio = _local_side_ratio(meta, gs, ge) if music_stereo else 0.0
        if music_stereo:
            is_music = local_ratio > MUSIC_SIDE_RATIO_THRESHOLD * 0.5 and energy > MUSIC_MIN_ENERGY
        else:
            is_music = energy > MUSIC_MIN_ENERGY * 4  # mono: sustained loud non-speech audio likely music
        if is_music:
            gap_evidence = True
            music_gaps.append((gs, ge))
            out_segments.append({
                "start": round(float(gs), 3),
                "end": round(float(ge), 3),
                "original": MUSIC_TAG,
                "translated": MUSIC_TAG,
                "kind": "music",
            })

    if not music_stereo and gap_evidence:
        music_detected = True
    meta["music_detected"] = bool(music_detected)

    # If music is present and there are no speech segments at all, keep a clear marker
    if not speech and not out_segments:
        overall_energy = _mean_env(total_env, hop, 0.0, duration) if duration > 0 else 0.0
        if overall_energy > MUSIC_MIN_ENERGY:
            out_segments.append({
                "start": 0.0,
                "end": round(duration, 3) if duration > 0 else 0.0,
                "original": MUSIC_TAG,
                "translated": MUSIC_TAG,
                "kind": "music",
            })
            meta["music_detected"] = True
    elif not speech and out_segments:
        meta["music_detected"] = True

    for seg in speech:
        translated = seg.get("translated", "") or ""
        kind = "speech"
        tag = ""
        if music_detected and translated and translated != MUSIC_TAG:
            # tag as lyrics when music is clearly present under this segment
            if music_stereo:
                local_ratio = _local_side_ratio(meta, seg["start"], seg["end"])
                under_music = local_ratio > MUSIC_SIDE_RATIO_THRESHOLD * 0.5
            else:
                under_music = True  # mono music detected from gaps; best-effort lyric tag
            if under_music:
                if not translated.startswith(LYRICS_TAG):
                    # RLM keeps RTL rendering so the tag sits at the start of Arabic lines
                    translated = LYRICS_TAG + " \u200f" + translated
                tag = "lyrics"
                kind = "lyrics"
        if not translated:
            translated = seg.get("text", "")
        out_segments.append({
            "start": round(float(seg["start"]), 3),
            "end": round(float(seg["end"]), 3),
            "original": seg.get("text", ""),
            "translated": translated,
            "kind": kind,
            "tag": tag,
            "source_language": seg.get("language", "en"),
        })

    out_segments.sort(key=lambda s: (s["start"], 0 if s.get("kind") == "music" else 1))
    return out_segments


# ===========================================================================
# Full pipeline (lazy models + temp workspace + cleanup)
# ===========================================================================
class VidTransPipeline:
    """Offline video translation pipeline used by GUI and headless self-test."""

    def __init__(self, glossary_path=None, log_cb=None):
        self.log_cb = log_cb
        self.translation = TranslationEngine(glossary=load_glossary(extra_path=glossary_path))
        self._load_lock = threading.Lock()
        self.whisper_model = None
        self.models_loaded = False
        self.load_error = None
        self.last_diagnostics = {}

    def _emit(self, msg):
        log_info(msg)
        if self.log_cb:
            try:
                self.log_cb(msg)
            except Exception:
                pass

    def load_models(self, status_cb=None):
        """Load Whisper + Argos lazily. Thread-safe and idempotent."""
        with self._load_lock:
            if self.models_loaded:
                return True
            try:
                if status_cb:
                    status_cb("loading")
                t0 = time.time()
                configure_runtime_environment()
                # Translation engine (Argos) initialization
                self.translation.initialize()
                # Whisper model
                if self.whisper_model is None:
                    whisper_path = get_whisper_model_path()
                    if not whisper_path:
                        raise ModelLoadError("نموذج Whisper (base.pt) غير موجود!")
                    import whisper as _whisper
                    self._whisper = _whisper
                    log_info("Loading Whisper model: %s" % whisper_path)
                    self.whisper_model = _whisper.load_model(whisper_path, device="cpu")
                self.models_loaded = True
                self.load_error = None
                log_info("All models loaded in %.2fs" % (time.time() - t0))
                if status_cb:
                    status_cb("ready")
                return True
            except Exception as exc:
                self.load_error = exc
                log_error("Model loading failed: %s" % exc, exc_info=True)
                if status_cb:
                    status_cb("error")
                raise

    def _new_workspace(self) -> Path:
        ws = Path(tempfile.mkdtemp(prefix="VidTrans_", dir=tempfile.gettempdir()))
        return ws

    def _cleanup_stale_workspaces(self):
        try:
            tmp = Path(tempfile.gettempdir())
            now = time.time()
            for p in tmp.glob("VidTrans_*"):
                try:
                    if p.is_dir() and now - p.stat().st_mtime > 24 * 3600:
                        shutil.rmtree(p, ignore_errors=True)
                except Exception:
                    pass
        except Exception:
            pass

    def run(self, video_path, status_cb=None, progress_cb=None, srt_path=None):
        """Translate a video file completely offline.

        Returns dict: segments, full_text, translated_full, diagnostics.
        Temp files are always cleaned up.
        """
        video_path = str(video_path or "")
        if not video_path or not os.path.isfile(video_path):
            raise VidTransError("لا يوجد فيديو صالح.")
        self.load_models()
        self._cleanup_stale_workspaces()
        ws = self._new_workspace()
        t_start = time.time()
        diagnostics = {
            "video": video_path,
            "offline": True,
            "workspace": str(ws),
            "music_detected": False,
            "separation_mode": None,
            "segments": 0,
            "speech_segments": 0,
            "music_segments": 0,
            "lyrics_segments": 0,
            "timings": {},
        }
        try:
            def _status(msg):
                if status_cb:
                    try:
                        status_cb(msg)
                    except Exception:
                        pass

            _status("probe")
            probe = probe_media(video_path)
            diagnostics["probe"] = probe
            log_info("Probe: %s" % probe)
            if (probe and probe.get("has_audio") is False
                    and (probe.get("duration", 0.0) > 0 or probe.get("has_video"))):
                raise NoAudioError("لا يحتوي الفيديو على مسار صوتي.")

            _status("extracting")
            t0 = time.time()
            meta = extract_and_prepare_audio(video_path, ws, log_cb=self._emit)
            diagnostics["timings"]["extract_audio"] = round(time.time() - t0, 2)
            diagnostics["audio"] = {
                "duration": meta["duration"],
                "side_ratio": meta["side_ratio"],
                "music_stereo": meta["music_stereo"],
                "separation_mode": meta["separation_mode"],
                "sr": meta["sr"],
            }
            diagnostics["separation_mode"] = meta["separation_mode"]
            duration = meta["duration"]

            _status("transcribing")
            t0 = time.time()

            def _chunk_progress(done, total):
                if progress_cb:
                    try:
                        progress_cb("transcribe", done, total)
                    except Exception:
                        pass

            raw_segments = transcribe_chunks(
                meta["stt_path"], meta["sr"], duration, self.whisper_model,
                music_detected=meta["music_stereo"], progress_cb=_chunk_progress,
            )
            diagnostics["timings"]["transcribe"] = round(time.time() - t0, 2)
            log_info("STT produced %d segments in %.2fs" % (len(raw_segments), diagnostics["timings"]["transcribe"]))

            _status("translating")
            t0 = time.time()
            # Translate unique speech segments in one batch (cache avoids repeats)
            texts = [s["text"] for s in raw_segments]
            translations = self.translation.translate_segments(texts, src_lang="en") if texts else []
            for seg, tr in zip(raw_segments, translations):
                seg["translated"] = tr
            diagnostics["timings"]["translate"] = round(time.time() - t0, 2)
            diagnostics["translation_stats"] = dict(self.translation.stats)

            final_segments = build_music_and_lyrics_tags(raw_segments, meta)
            diagnostics["music_detected"] = bool(meta.get("music_detected"))
            diagnostics["segments"] = len(final_segments)
            diagnostics["speech_segments"] = sum(1 for s in final_segments if s.get("kind") in ("speech", "lyrics"))
            diagnostics["music_segments"] = sum(1 for s in final_segments if s.get("kind") == "music")
            diagnostics["lyrics_segments"] = sum(1 for s in final_segments if s.get("kind") == "lyrics")

            full_text = " ".join(s.get("original", "") for s in final_segments if s.get("kind") != "music")
            translated_full = "\n".join(s.get("translated", "") for s in final_segments)

            if srt_path:
                write_srt(final_segments, srt_path)
                diagnostics["srt_path"] = str(srt_path)

            diagnostics["timings"]["total"] = round(time.time() - t_start, 2)
            self.last_diagnostics = diagnostics
            log_info("Pipeline finished: %s" % json.dumps({k: v for k, v in diagnostics.items() if k != "probe"}, ensure_ascii=False, default=str))
            return {
                "segments": final_segments,
                "full_text": full_text,
                "translated_full": translated_full,
                "diagnostics": diagnostics,
            }
        except Exception as exc:
            log_error("Pipeline failed: %s" % exc, exc_info=True)
            raise
        finally:
            try:
                shutil.rmtree(ws, ignore_errors=True)
            except Exception:
                pass


# ===========================================================================
# Subtitle burning (backend helper)
# ===========================================================================
def _escape_ffmpeg_filter_path(path):
    s = str(path).replace("\\", "/")
    # escape colon (drive letter) and single quotes for the subtitles filter
    s = s.replace(":", "\\:")
    s = s.replace("'", "\\'")
    s = s.replace("[", "\\[").replace("]", "\\]").replace(",", "\\,")
    return s


def burn_subtitles_into_video(video_path, segments, output_path, progress_cb=None):
    """Burn Arabic/translated subtitles into a video using the bundled ffmpeg."""
    if not segments:
        raise VidTransError("لا يوجد نص مترجم للدمج!")
    if not video_path or not os.path.isfile(video_path):
        raise VidTransError("الرجاء تحميل فيديو أولاً!")
    ffmpeg = get_ffmpeg_path()
    ws = Path(tempfile.mkdtemp(prefix="VidTrans_burn_", dir=tempfile.gettempdir()))
    srt_path = ws / "subs.srt"
    try:
        write_srt(segments, srt_path)
        srt_ffmpeg = _escape_ffmpeg_filter_path(str(srt_path))
        vf = ("subtitles='%s':force_style='FontName=Arial,FontSize=24,"
              "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=2'" % srt_ffmpeg)
        out_dir = os.path.dirname(os.path.abspath(output_path))
        if out_dir and not os.path.isdir(out_dir):
            os.makedirs(out_dir, exist_ok=True)
        base_cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(video_path), "-vf", vf, "-c:v", "libx264", "-preset", "medium",
                    "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]

        def _run(cmd):
            log_info("Burn command: %s" % " ".join(cmd))
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
            err = b""
            try:
                # ffmpeg -progress pipe output could be parsed; stderr is captured to avoid deadlocks
                err = proc.communicate(timeout=None)[1]
            finally:
                if proc.poll() is None:
                    proc.kill()
            return proc.returncode, _decode(err)

        rc, err = _run(base_cmd + ["-c:a", "copy", str(output_path)])
        if rc != 0:
            log_warning("Burn with -c:a copy failed (rc=%s): %s" % (rc, err[-500:]))
            # Retry with AAC audio transcode for containers/codecs that refuse copy
            rc2, err2 = _run(base_cmd + ["-c:a", "aac", "-b:a", "128k", str(output_path)])
            if rc2 != 0:
                raise MediaError("فشل الدمج: %s" % (err2.strip()[-800:] or err.strip()[-800:]))
        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise MediaError("فشل الدمج: لم يتم إنشاء ملف الإخراج")
        return output_path
    finally:
        try:
            shutil.rmtree(ws, ignore_errors=True)
        except Exception:
            pass


# ===========================================================================
# Headless self-test / offline verification mode
# ===========================================================================
def run_selftest_from_env():
    """Headless pipeline test used for build verification (VIDTRANS_SELFTEST=1).

    Env: VIDTRANS_TEST_VIDEO (input), VIDTRANS_TEST_OUT (output dir),
         VIDTRANS_TEST_GLOSSARY (optional glossary path),
         VIDTRANS_TEST_BURN=1 to also test subtitle burn-in.
    Writes report.json + subtitle.srt into output directory and returns exit code.
    """
    setup_logging()
    install_excepthook()
    block_network_if_requested()
    out_dir = Path(os.environ.get("VIDTRANS_TEST_OUT") or tempfile.mkdtemp(prefix="VidTrans_test_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    video = os.environ.get("VIDTRANS_TEST_VIDEO") or ""
    report = {"ok": False, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "frozen": is_frozen(),
              "python": sys.version, "executable": sys.executable, "meipass": str(get_base_path())}
    t0 = time.time()
    try:
        pipe = VidTransPipeline(glossary_path=os.environ.get("VIDTRANS_TEST_GLOSSARY"),
                                log_cb=lambda m: print("[log]", m, flush=True))
        pipe.load_models()
        report["model_load_seconds"] = round(time.time() - t0, 2)
        srt_path = out_dir / "subtitle.srt"
        result = pipe.run(video, srt_path=str(srt_path))
        report["ok"] = True
        report["total_seconds"] = round(time.time() - t0, 2)
        report["diagnostics"] = result["diagnostics"]
        report["segments"] = result["segments"]
        report["full_text"] = result["full_text"]
        report["translated_full"] = result["translated_full"]
        report["srt_path"] = str(srt_path)
        report["srt_bytes"] = srt_path.stat().st_size if srt_path.exists() else 0
        try:
            with open(srt_path, "r", encoding="utf-8") as fh:
                report["srt_content"] = fh.read()
        except Exception:
            report["srt_content"] = ""
        if os.environ.get("VIDTRANS_TEST_BURN") == "1":
            burn_out = out_dir / "burned.mp4"
            burn_subtitles_into_video(video, result["segments"], str(burn_out))
            report["burned_path"] = str(burn_out)
            report["burned_bytes"] = burn_out.stat().st_size if burn_out.exists() else 0
            report["burn_probe"] = probe_media(burn_out) if burn_out.exists() else {}
    except Exception as exc:
        report["error"] = str(exc)
        report["traceback"] = __import__("traceback").format_exc()
        log_error("Self-test failed", exc_info=True)
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(out_dir / "report.json", "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2, default=str)
    except Exception:
        pass
    print("[selftest] ok=%s out=%s total=%.2fs" % (report.get("ok"), out_dir, time.time() - t0), flush=True)
    return 0 if report.get("ok") else 1
