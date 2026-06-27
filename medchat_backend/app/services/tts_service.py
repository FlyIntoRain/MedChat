# app/services/tts_service.py
import os
import uuid
import asyncio
import requests
import dashscope
import time
from dotenv import load_dotenv

# load_dotenv(dotenv_path=".env.local")

dashscope.base_http_api_url = 'https://dashscope.aliyuncs.com/api/v1'

VOICE_ID = "qwen-tts-vd-bailian-voice-20260417213012921-1c1d"
MODEL    = "qwen3-tts-vd-2026-01-26"
SAVE_DIR = r"C:\Users\zqfzq\Desktop\doctor_voice"


def _call_tts_sync(text: str) -> str:
    """同步调用阿里云 TTS，返回本地音频路径。供 asyncio.to_thread 调用。"""
    api_key = "sk-ce70ab17"

    response = dashscope.MultiModalConversation.call(
        model=MODEL,
        api_key=api_key,
        text=text,
        voice=VOICE_ID,
        language_type="Chinese",
        stream=False,
    )

    if response.status_code != 200:
        raise Exception(f"TTS 调用失败: {response.code} - {response.message}")

    audio_url = response.output.audio.url
    if not audio_url:
        raise Exception("响应中没有音频 URL，请检查 voice_id 和 model 是否匹配")

    audio_response = requests.get(audio_url, timeout=30)
    audio_response.raise_for_status()
    current_ts = int(time.time() * 1000)
    file_name = f"patient_reply_{current_ts}.wav"
    os.makedirs(SAVE_DIR, exist_ok=True)
    audio_path = os.path.join(SAVE_DIR, file_name)

    with open(audio_path, "wb") as f:
        f.write(audio_response.content)

    return audio_path


async def text_to_speech(text: str) -> str:
    """异步包装，避免阻塞 FastAPI 主线程。"""
    return await asyncio.to_thread(_call_tts_sync, text)