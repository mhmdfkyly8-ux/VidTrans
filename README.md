# VidTrans - Offline Video Translator (English to Arabic)

VidTrans is a local, offline desktop application that translates videos from English to Arabic using Python, Whisper, and Argos Translate models.

## 📥 Download & Run (Important)

To run the program without manually installing libraries or downloading models:

1. Go to the **[Releases](https://github.com/mhmdfkyly8-ux/VidTrans/releases/tag/v1.1)** section.
2. Download all files listed under **Assets**:
   - `argos_packages.zip` (Translation models)
   - `base.pt` (Whisper speech recognition model)
   - `ffmpeg.exe` and `ffprobe.exe` (Video/audio processing tools).
3. Extract `argos_packages.zip` into the same folder as the program.
4. Run `VidTrans.exe` (or run the Python script). The program works completely offline.
5. to download `VidTrans.exe` this link (https://github.com/mhmdfkyly8-ux/VidTrans/releases/download/v1.1.0/VidTrans.exe).

## 📂 Project Structure

- `translator1.py` — Main application source code
- `VidTrans.spec` — PyInstaller build configuration
- `LICENSE` — GPL-3.0 License

## ⚖️ License

This project is licensed under the **GPL-3.0 License**. Any derivative work must remain open-source under the same license.
