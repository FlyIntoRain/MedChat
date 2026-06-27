# 接口层
import json
import os
os.environ['NO_PROXY'] = 'dashscope.aliyuncs.com'
import re
import io
import base64

import asyncio
import time
import traceback
import requests

import dashscope
from fastapi import APIRouter, HTTPException
from openai import AsyncOpenAI

from app.core.config import settings
from app.core.redis_client import redis_pool
from app.services.llm_service import get_chat_response, clear_chat_history, evaluate_dialogue, get_doctor_advice_stream
from app.schemas.chat import ChatRequest, ChatResponse, ScenesResponse, AudioRequest, AudioResponse, AdviceResponse
from app.services.scene_service import get_scene_config, get_all_scenarios_with_scenes
from app.models.record import ConsultationRecord, Base
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Depends
from app.core.database import get_db, engine
from typing import Optional
from fastapi import Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from app.services.tts_service import text_to_speech
from typing import AsyncGenerator

from dotenv import load_dotenv
load_dotenv(dotenv_path=".env.local")

router = APIRouter()

def extract_feel_and_text(reply: str):
    feels = re.findall(r'（[^）]*）|\([^)]*\)', reply)
    clean = re.sub(r'（[^）]*）|\([^)]*\)', '', reply).strip()
    return ''.join(feels), clean

@router.post("/chat", response_model=ChatResponse)
async def chat_with_patient(request: ChatRequest):
    try:
        full_reply = ""
        async for chunk in get_chat_response(request.session_id, request.message, request.scene_key):
            full_reply += chunk

        clean_reply = full_reply

        audio_path = None
        try:
            audio_path = await text_to_speech(clean_reply)
            print(f"[TTS 合成成功] 音频保存至: {audio_path}")
        except Exception as tts_err:
            print(f"[TTS 合成失败，跳过] {tts_err}")

        return ChatResponse(
            reply=full_reply,
            audio_path=audio_path
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/chat/clear")
async def clear_session(request: ChatRequest):
    try:
        await clear_chat_history(request.session_id, request.scene_key)
        advice_key = f"advice_history:{request.session_id}:{request.scene_key}"
        await redis_pool.delete(advice_key)
        return {"reply": "对话已重置", "status": "success"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/chat/finish")
async def finish_consultation(request: ChatRequest, db: AsyncSession = Depends(get_db)):
    redis_key = f"chat_history:{request.session_id}:{request.scene_key}"

    # 1. 从 Redis 提取所有对话记录
    history_str = await redis_pool.get(redis_key)
    if not history_str:
        return {"message": "没有找到对话记录"}

    history = json.loads(history_str)

    # 2. 调用 AI 进行 SEGUE 评分
    evaluation = await evaluate_dialogue(history, request.scene_key)

    # 3. 持久化到 PostgreSQL
    new_record = ConsultationRecord(
        session_id=request.session_id,
        dialogue_history=history,
        total_score=evaluation["total_score"],
        feedback_json=evaluation
    )
    db.add(new_record)
    await db.commit()

    # 4. 评分完成后，清理 Redis
    await redis_pool.delete(redis_key)

    # 5. 返回评分结果
    return {
        "status": "success",
        "display_score": evaluation["display_score"],
        "patient_education_level": evaluation["patient_education_level"],
        "report": evaluation,  # UE5 原有逻辑从 report.score_details 取数据，保持不变
        "stage_report": evaluation["stage_report"],  # 新增：阶段汇总报告
        "dialogue_history": history,
    }

@router.get("/scenes", response_model=ScenesResponse)
async def list_scenes(
    # 增加这个参数，None 表示它是可选的（不传就查全部）
    scene_key: Optional[str] = Query(None, description="要过滤的场景Key")
):
    try:
        # 将参数传递给你的数据库查询函数
        data = await get_all_scenarios_with_scenes(scene_key=scene_key)
        return {"status": "success", "data": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))





# 🌟【最新重构：全异步零阻塞非流式合成+内存秒下载】
async def get_tts_audio_base64_json(text: str, instruction: str) -> str:
    """
    在后台线程安全、一次性获取整句的音频 Base64。
    完全抛弃了有死锁风险的同步循环，100% 避开 asyncio 主线程卡死！
    """

    # 阿里同步调用方法
    def call_tts_sync():
        dashscope.base_http_api_url = 'https://dashscope.aliyuncs.com/api/v1'
        return dashscope.MultiModalConversation.call(
            api_key="sk-ws-H.RPERXXD.haQN.MEUCIGneBuvBQjwZaLwNaECalVIGBes7ZFzvdGavzODcigwAAiEA6wSsRtN-ZzoxumEJ9KGQQ_WIaNeiZxXov2Zf0V91R6g",
            model="qwen3-tts-flash",  # 如果用情感控制请改为 "qwen3-tts-instruct-flash"
            text=text,
            voice="Arthur",
            language_type="Chinese",
            # instructions=instruction, # 如果开启情感控制请取消此行注释
            stream=False  # 👈 彻底设为 False！关闭流式，直接拿整包 URL！
        )

    # 1. 异步在后台线程获取阿里的临时下载 URL (通常只需 100ms - 200ms)
    response = await asyncio.to_thread(call_tts_sync)

    if response.status_code != 200:
        print(
            f"❌ [TTS 阿里返回错误] 状态码: {response.status_code} | 错误代码: {response.code} | 错误信息: {response.message}")
        raise Exception(f"阿里云语音合成失败: [{response.code}] {response.message}")

    # 获取阿里云返回的临时音频下载链接
    audio_url = response.output.audio.url
    print(f"🔗 [TTS 临时下载链接]: {audio_url}")

    # 2. 🌟 在内存中瞬间将这个音频字节下载下来（0 磁盘读写）
    def download_audio_bytes():
        r = requests.get(audio_url)
        if r.status_code == 200:
            return r.content
        raise Exception(f"从阿里云 OSS 下载音频失败: {r.status_code}")

    audio_bytes = await asyncio.to_thread(download_audio_bytes)

    # 3. 将下载的字节转为 Base64 并返回给接口
    return base64.b64encode(audio_bytes).decode("utf-8")

# 🌟 【全异步、零阻塞、线程安全的流式语音合成生成器】
async def qwen_tts_stream_generator(text: str, instruction: str) -> AsyncGenerator[str, None]:
    """
    通过线程池分片迭代，将阿里的同步阻塞流转化为绝对安全的 AsyncGenerator
    """
    print(f"\n📢 [流式 TTS 启动] 准备合成文本 (字数: {len(text)}): '{text}'")

    api_key = "sk-ws-H.RPERXXD.haQN.MEUCIGneBuvBQjwZaLwNaECalVIGBes7ZFzvdGavzODcigwAAiEA6wSsRtN-ZzoxumEJ9KGQQ_WIaNeiZxXov2Zf0V91R6g"

    # 定义同步的阿里 TTS 调用
    def call_tts():
        dashscope.base_http_api_url = 'https://dashscope.aliyuncs.com/api/v1'
        return dashscope.MultiModalConversation.call(
            api_key=api_key,
            model="qwen3-tts-flash",  # 情绪指令控制版
            text=text,
            voice="Arthur",
            language_type="Chinese",
            stream=True  # 👈 开启阿里原生流式
        )

    # 1. 异步建立连接并获取同步生成器对象
    try:
        response = await asyncio.to_thread(call_tts)
    except Exception as e:
        print(f"❌ [TTS 连接建立失败] {e}")
        raise e

    # 2. 🌟【核心黑科技】：编写一个安全的、跑在后台线程池的同步 next() 提取函数
    def get_next_chunk(iterator):
        try:
            return next(iterator)  # 👈 同步获取下一帧（如果网络阻塞，会卡在后台线程）
        except StopIteration:
            return None  # 迭代正常结束
        except Exception as err:
            return err  # 发生网络异常，返回异常对象

    chunk_idx = 0
    total_bytes = 0

    # 3. 异步循环：每次迭代将阻塞的 next() 动作托管给线程池，实现非阻塞流式生成器！
    while True:
        # 🌟【终极看门狗保护：跨线程超时熔断机制】
        # 我们将线程任务放入 asyncio.wait_for 中，如果因网络丢包导致后台线程卡死超过 5 秒，
        # 主线程立刻抛出 TimeoutError，防止整个系统无限转圈等待！
        try:
            chunk = await asyncio.wait_for(
                asyncio.to_thread(get_next_chunk, response),
                timeout=5.0  # 👈 🌟 设定 5.0 秒硬超时的看门狗！
            )
        except asyncio.TimeoutError:
            # 一旦 5 秒无响应，立刻在控制台打印红色警告，并向上抛出友好异常
            print("❌ [TTS 终极看门狗：检测到连接假死/网络丢包] 5.0秒内未收到阿里任何数据，已强行熔断！")
            raise Exception("语音合成服务连接假死或响应超时，请检查您的网络代理或网络状态。")

        if chunk is None:
            # 迭代正常结束，退出循环
            break

        if isinstance(chunk, Exception):
            # 如果中途网络断开，抛出异常
            print(f"❌ [TTS 传输中途中断] {chunk}")
            raise chunk

        # 4. 状态码校验（挂在每个 chunk 身上）
        if chunk.status_code != 200:
            print(
                f"❌ [TTS 阿里返回错误] 状态码: {chunk.status_code} | 错误代码: {chunk.code} | 错误信息: {chunk.message}")
            raise Exception(f"阿里云语音合成失败: [{chunk.code}] {chunk.message}")

        if chunk.output is not None and chunk.output.audio is not None:
            audio_data = chunk.output.audio.data
            if audio_data:
                chunk_idx += 1
                # 打印前 3 个碎片信息
                if chunk_idx <= 3:
                    print(
                        f"   [流式 TTS 接收] 成功接收第 {chunk_idx} 帧 | 大小: {len(base64.b64decode(audio_data))} 字节")

                # 向上吐出 Base64 语音片段
                yield audio_data

    print(f"🏁 [流式 TTS 接收完毕] 收到 stop 信号。共计接收碎片: {chunk_idx} 个 | 总大小: {total_bytes / 1024:.2f} KB\n")


@router.post("/chat/audio_to_text")
async def process_local_audio(request: AudioRequest):
    try:
        start_total = time.time()

        start_asr = time.time()
        audio_mime_type = "audio/wav"
        data_uri = f"data:{audio_mime_type};base64,{request.audio_base64}"
        messages = [
            {"role": "user", "content": [{"audio": data_uri}]}
        ]

        # 定义一个同步函数来调用阿里云 API
        def call_dashscope_asr():
            dashscope.base_http_api_url = 'https://dashscope.aliyuncs.com/api/v1'
            return dashscope.MultiModalConversation.call(
                api_key="sk-ws-H.RPERXXD.haQN.MEUCIGneBuvBQjwZaLwNaECalVIGBes7ZFzvdGavzODcigwAAiEA6wSsRtN-ZzoxumEJ9KGQQ_WIaNeiZxXov2Zf0V91R6g",  # 推荐使用配置变量，安全合规
                model="qwen3-asr-flash",
                messages=messages,
                result_format="message",
                asr_options={
                    "language": "zh",  # 强制中文识别
                    "enable_itn": False  # 保持中文数字原始口语状态
                }
            )

        # 3. 使用 asyncio.to_thread 异步执行，避免阻塞 FastAPI 主线程
        response = await asyncio.to_thread(call_dashscope_asr)

        # 4. 检查 API 是否报错
        if response.status_code != 200:
            raise Exception(f"阿里云接口错误: [{response.code}] {response.message}")

        # 5. 安全地解析返回的 JSON，提取识别出的文本
        recognized_text = ""
        try:
            content = response.output.choices[0].message.content
            if isinstance(content, list) and len(content) > 0:
                recognized_text = content[0].get("text", "")
            elif isinstance(content, str):
                recognized_text = content
        except (IndexError, AttributeError, KeyError) as e:
            raise Exception(f"解析通义千问返回数据失败: {response}")

        print(f"[内存 ASR 识别成功] 医生说: {recognized_text}")

        asr_time = time.time() - start_asr
        print(f"\n--- ⏱️ 耗时诊断报告 ---")
        print(f"1. 语音识别 (ASR) 耗时: {asr_time:.2f}s")

        start_llm = time.time()
        # 获取流生成器
        llm_generator = get_chat_response(
            request.session_id,
            recognized_text,
            request.scene_key
        )

        # SSE 辅助函数增加内部 try-except 保护
        async def sse_helper():
            try:
                patient_instruction = "你是一个50岁的中年男性患者，现在突发极其严重的心绞痛，体力不支。请全程用极其痛苦、虚弱、吃力且非常缓慢的语速说话，声音要颤抖。"
                is_first_sentence = True
                animation_sent = False
                # A. 边收到大模型的句子...
                async for sentence, animation in llm_generator:
                    if is_first_sentence:
                        # 核心测量：大模型想出第一句话的时间
                        llm_time = time.time() - start_llm
                        print(f"2. 大模型首句生成 (LLM) 耗时: {llm_time:.2f}s")
                        print(f"-> 收到大模型首句: {sentence} | 动捕指令: {animation}")
                        print(f"-> 收到大模型首句: {sentence}")
                        is_first_sentence = False
                    else:
                        print(f"-> 收到大模型后续句: {sentence} | 动捕指令: {animation}")

                    start_tts = time.time()
                    # 瞬间启动这一小句的流式 TTS
                    combined_audio_base64 = await get_tts_audio_base64_json(sentence, patient_instruction)
                    tts_time = time.time() - start_tts
                    if not is_first_sentence:
                        print(f"3. 首句语音合成 (TTS) 耗时: {tts_time:.2f}s")
                        # 打印总共的“体感延迟时间”
                        total_perceived_delay = time.time() - start_total
                        print(f"🎉 医生松手到大爷开口的【总体感延迟】: {total_perceived_delay:.2f}s")
                        print(f"----------------------\n")

                    # 如果这句拼接出来的声音是空的，跳过不发
                    if not combined_audio_base64:
                        continue

                    sent_animation = ""
                    if not animation_sent:
                        sent_animation = animation
                        animation_sent = True
                        print(f"🚀 [首次装箱下发动作]: {sent_animation}")
                    else:
                        print(f"🤫 [后续流式句，动捕指令置空放行]")

                    # 打包发给您的 UE5 C++ SSE 客户端
                    payload = {
                        "doctor_text": recognized_text,
                        "text": sentence,
                        "audio_base64_chunk": combined_audio_base64,  # 👈 此时传入的是整句、连贯的音频！
                        "animation": sent_animation,
                        "sample_rate": 24000,
                        "is_done": False
                    }
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

                # 全部对话生成结束，发送结束标志
                yield f"data: [DONE]\n\n"

            except Exception as inner_err:
                import traceback
                print(f"❌ [流式传输内部崩溃] 错误原因: {str(inner_err)}")
                traceback.print_exc()
                yield f"data: {json.dumps({'error': str(inner_err)})}\n\n"

        # 👈 修复：补齐原本缺失的返回值！返回标准的 HTTP SSE 响应
        return StreamingResponse(sse_helper(), media_type="text/event-stream")

    except Exception as stream_err:
        import traceback
        print(f"❌ [ASR顶层链路崩溃] 错误原因: {str(stream_err)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(stream_err))


@router.post("/chat/text_stream")
async def chat_text_stream(request: ChatRequest):
    try:
        llm_generator = get_chat_response(
            request.session_id,
            request.message,
            request.scene_key
        )

        async def sse_helper():
            try:
                patient_instruction = "你是一个50岁的中年男性患者，现在突发极其严重的心绞痛，体力不支。请全程用极其痛苦、虚弱、吃力且非常缓慢的语速说话，声音要颤抖。"
                animation_sent = False
                async for sentence, animation in llm_generator:
                    combined_audio_base64 = ""
                    try:
                        combined_audio_base64 = await get_tts_audio_base64_json(sentence, patient_instruction)
                    except Exception as tts_err:
                        print(f"[TTS 合成失败，跳过该句] {tts_err}")

                    sent_animation = ""
                    if not animation_sent:
                        sent_animation = animation
                        animation_sent = True
                        print(f"🚀 [文字流首次下发动作]: {sent_animation}")
                    else:
                        print(f"🤫 [文字流后续句，动捕指令置空放行]")

                    # 🌟【核心修复 4】：在 payload 中新增只下发一次的 animation 字段！
                    payload = {
                        "doctor_text": request.message,
                        "text": sentence,
                        "audio_base64_chunk": combined_audio_base64,
                        "animation": sent_animation,  # 👈 只在第一句有值，后面全部是 ""
                        "sample_rate": 24000,
                        "is_done": False
                    }
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

                yield f"data: [DONE]\n\n"

            except Exception as inner_err:
                import traceback
                print(f"❌ [文字流式传输内部崩溃] 错误原因: {str(inner_err)}")
                traceback.print_exc()
                yield f"data: {json.dumps({'error': str(inner_err)})}\n\n"

        return StreamingResponse(sse_helper(), media_type="text/event-stream")

    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/chat/advice_stream")
async def advice_stream(request: ChatRequest):
    try:
        advice_generator = get_doctor_advice_stream(
            request.session_id,
            request.scene_key,
            request.message
        )

        async def sse_helper():
            try:
                async for sentence in advice_generator:
                    payload = {
                        "doctor_text": request.message or "",
                        "text": sentence,
                        "audio_base64_chunk": "",
                        "sample_rate": 24000,
                        "is_done": False
                    }
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

                yield f"data: [DONE]\n\n"

            except Exception as inner_err:
                import traceback
                print(f"❌ [建议流式传输内部崩溃] 错误原因: {str(inner_err)}")
                traceback.print_exc()
                yield f"data: {json.dumps({'error': str(inner_err)})}\n\n"

        return StreamingResponse(sse_helper(), media_type="text/event-stream")

    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/chat/advice/clear")
async def clear_advice_session(request: ChatRequest):
    try:
        advice_key = f"advice_history:{request.session_id}:{request.scene_key}"
        await redis_pool.delete(advice_key)
        return {"status": "success", "reply": "顾问对话已重置"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


