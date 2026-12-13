"""Volcengine Doubao Seed TTS 3.0 HTTP streaming provider (X-Api-Key auth)."""
import base64
import json
import os
import uuid
from datetime import datetime

import httpx

from config.logger import setup_logging
from core.providers.tts.base import TTSProviderBase

TAG = __name__
logger = setup_logging()

DEFAULT_ENDPOINT = "https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice_id}/streaming"


class TTSProvider(TTSProviderBase):
    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        self.voice = str(config.get("private_voice") or config.get("voice") or "").strip()
        self.api_key = str(config.get("api_key") or "").strip()
        self.model_id = str(config.get("model_id") or "doubao-seed-tts-3.0").strip()
        self.endpoint = str(config.get("endpoint") or DEFAULT_ENDPOINT).strip()
        self.timeout = float(config.get("tts_timeout") or 15)
        self.audio_file_type = "mp3"

    def generate_filename(self, extension=".mp3"):
        return os.path.join(
            self.output_file,
            f"tts-{datetime.now().date()}@{uuid.uuid4().hex}{extension}",
        )

    def _build_url(self) -> str:
        if "{voice_id}" in self.endpoint:
            return self.endpoint.format(voice_id=self.voice)
        return self.endpoint

    async def text_to_speak(self, text, output_file):
        if not self.api_key:
            raise RuntimeError("豆包语音合成 3.0 缺少 API Key")
        if not self.voice:
            raise RuntimeError("豆包语音合成 3.0 缺少音色 ID")

        url = self._build_url()
        headers = {
            "X-Api-Key": self.api_key,
            "Content-Type": "application/json",
            "X-Request-Id": uuid.uuid4().hex,
        }
        payload = {
            "text": str(text or ""),
            "model_id": self.model_id,
            "enable_subtitle": False,
        }

        chunks: list[bytes] = []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", errors="replace").strip()
                    raise RuntimeError(f"豆包语音合成失败({resp.status_code}): {body[:300]}")
                async for line in resp.aiter_lines():
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    ev_type = ev.get("event")
                    if ev_type == "audio" and ev.get("audio"):
                        chunks.append(base64.b64decode(ev["audio"]))
                    elif ev_type == "error":
                        msg = ev.get("message") or ev.get("error") or json.dumps(ev, ensure_ascii=False)
                        raise RuntimeError(f"豆包语音合成错误: {msg}")

        audio_bytes = b"".join(chunks)
        if not audio_bytes:
            raise RuntimeError("豆包语音合成未返回音频数据")

        if output_file:
            os.makedirs(os.path.dirname(output_file), exist_ok=True)
            with open(output_file, "wb") as f:
                f.write(audio_bytes)
            return None
        return audio_bytes
