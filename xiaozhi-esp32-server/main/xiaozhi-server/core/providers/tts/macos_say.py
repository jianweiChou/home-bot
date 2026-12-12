"""macOS native offline TTS provider via `/usr/bin/say` (zero cost, ~0.2s latency)."""
import asyncio
import os
import tempfile
import uuid
from datetime import datetime

from core.providers.tts.base import TTSProviderBase


class TTSProvider(TTSProviderBase):
    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        self.voice = str(config.get("private_voice") or config.get("voice") or "Tingting").strip()
        self.audio_file_type = "wav"
        self.rate = config.get("rate")

    def generate_filename(self, extension=".wav"):
        return os.path.join(
            self.output_file,
            f"tts-{datetime.now().date()}@{uuid.uuid4().hex}{extension}",
        )

    async def text_to_speak(self, text, output_file):
        target = output_file
        cleanup = False
        if not target:
            fd, target = tempfile.mkstemp(prefix="macos_say_", suffix=".wav")
            os.close(fd)
            cleanup = True
        else:
            os.makedirs(os.path.dirname(target), exist_ok=True)

        cmd = [
            "/usr/bin/say",
            "-v",
            self.voice,
            "-o",
            target,
            "--file-format=WAVE",
            "--data-format=LEI16@24000",
        ]
        if self.rate:
            cmd.extend(["-r", str(self.rate)])
        cmd.append(str(text or ""))

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _out, err = await proc.communicate()
            if proc.returncode != 0:
                raise RuntimeError(f"macOS say 失败({proc.returncode}): {err.decode(errors='replace').strip()}")
            if not output_file:
                with open(target, "rb") as f:
                    return f.read()
        finally:
            if cleanup and os.path.exists(target):
                os.unlink(target)
