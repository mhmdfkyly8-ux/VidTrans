# VidTrans — Local Glossary (offline, no UI controls)

VidTrans enforces a built-in technical glossary (API, CPU, GPU, RAM, SSD, AI, …)
and additionally loads **local** glossary files. No network is used.

## Where to put glossary files

Place `glossary.json` and/or `glossary.csv` in either location (both are merged):

1. `%LOCALAPPDATA%\VidTrans\glossary.json` / `glossary.csv` (recommended for the exe)
2. Next to the app / project (`VidTrans\glossary.json` / `glossary.csv` in source mode)
3. Path in environment variable `VIDTRANS_GLOSSARY` (file or directory)

The built-in terms are always loaded first; local entries override them.

## Formats

`glossary.json`

```json
{
  "API": "واجهة برمجة التطبيقات",
  "welcome": "أهلاً وسهلاً بكم",
  "machine learning": "تعلّم الآلة"
}
```

Also accepted: `[{"source": "API", "target": "..."}]` or `[["API", "..."]]`.

`glossary.csv` (UTF-8, optional header row `source,target`)

```csv
source,target
channel,القناة
quantum computing,الحوسبة الكمومية
```

## How terms are enforced

1. Segment text is protected first (URLs, e-mails, code blocks/inline code, HTML/XML
   tags, timecodes, dates, numbers) with numeric placeholders `[9001]…` that the
   offline en→ar model preserves.
2. Segments already in Arabic (target language) are skipped.
3. Segments are translated in one batch through the offline Argos en→ar model.
4. If a glossary term was transliterated or lost, VidTrans translates the text
   around the term and splices the exact glossary target, so the term is always
   present. As a last resort the explicit mapping `(TERM: target)` is appended.
5. Protected spans are restored verbatim (missing ones are appended, never lost).
6. Repetition/loop/length guards retry sentence-by-sentence or lowercased, then
   squash repeated phrases.

Logs (UTF-8): `%LOCALAPPDATA%\VidTrans\logs\vidtrans.log`
