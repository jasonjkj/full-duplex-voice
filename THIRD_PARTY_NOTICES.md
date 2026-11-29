# Third-party notices

This project is MIT-licensed (see `LICENSE`). It uses the following
third-party components at runtime; each remains under its own license.

| Component | License | Notes |
|---|---|---|
| edge-tts | LGPL-3.0 (one file MIT) | Separate runtime dependency (`import edge_tts`), not modified, not vendored. Source: https://github.com/rany2/edge-tts |
| faster-whisper | MIT | Optional ASR backend |
| sherpa-onnx | Apache-2.0 | Optional ASR backend |
| aiohttp | Apache-2.0 | HTTP server/client |
| PyYAML | MIT | Config parsing |
| numpy | BSD-3-Clause | Numeric runtime |
| openai | Apache-2.0 | Optional LLM client |

## LGPL-3.0 compliance for edge-tts

- This repository does not include or modify edge-tts source code.
- edge-tts is installed separately (`pip install edge-tts`), so it can be
  replaced or upgraded independently of this repository.
- A copy of the LGPL-3.0 text is provided in `LICENSES/LGPL-3.0.txt`.

If you distribute a bundled binary (for example a frozen desktop app or APK)
that embeds edge-tts, re-check LGPL relinking obligations for that artifact.
