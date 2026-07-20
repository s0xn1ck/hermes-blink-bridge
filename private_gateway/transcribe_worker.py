#!/usr/bin/env python3
"""Run one Hermes-configured STT transcription and emit a minimal JSON result."""

import json
import sys

from tools.transcription_tools import transcribe_audio

result = transcribe_audio(sys.argv[1])
if not result.get("success"):
    raise SystemExit(str(result.get("error") or "Transcription failed"))
print(json.dumps({"text": str(result.get("transcript") or "").strip()}))
