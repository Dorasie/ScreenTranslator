Screen Translator (Windows)
===========================

1. Launch
   Run `ScreenTranslator.exe` from this folder.

2. User Data Locations
   - Settings: %LOCALAPPDATA%\ScreenTranslator\settings.json
   - Translation Cache: %LOCALAPPDATA%\ScreenTranslator\translations.sqlite3

3. Requirements & Notes
   - Windows 10/11 (64-bit).
   - Works best with games in Windowed or Borderless Windowed mode.
   - Bundled models: RapidOCR (English) and OPUS-MT EN->VI (CTranslate2 INT8).
   - Optional: Local Ollama or Cloud API can be configured in the Engine & Cache tab.
     API keys are never saved to disk.
