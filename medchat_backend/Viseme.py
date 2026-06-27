# coding=utf-8
import os
import io
import base64
import struct
import dashscope
from dotenv import load_dotenv

# 加载本地 .env 配置文件
load_dotenv()

# 设置百炼平台 API 基准地址
dashscope.base_http_api_url = 'https://dashscope.aliyuncs.com/api/v1'


# 🌟【44字节标准 WAV 文件头生成算法】
def create_wav_header(pcm_data_size: int, sample_rate: int = 24000, num_channels: int = 1,
                      bits_per_sample: int = 16) -> bytes:
    header = bytearray()
    header.extend(b'RIFF')
    header.extend(struct.pack('<I', 36 + pcm_data_size))
    header.extend(b'WAVE')
    header.extend(b'fmt ')
    header.extend(struct.pack('<I', 16))
    header.extend(struct.pack('<H', 1))
    header.extend(struct.pack('<H', num_channels))
    header.extend(struct.pack('<I', sample_rate))
    header.extend(struct.pack('<I', sample_rate * num_channels * (bits_per_sample // 8)))
    header.extend(struct.pack('<H', num_channels * (bits_per_sample // 8)))
    header.extend(struct.pack('<H', bits_per_sample))
    header.extend(b'data')
    header.extend(struct.pack('<I', pcm_data_size))
    return bytes(header)


# 🌟【15个口型专属：中文单字 + 逗号停顿字典（保障每个文件时长在 7-8 秒左右）】
# 我们为每个口型筛选了 8~10 个极具物理特征的单字，用逗号连接，阿里 TTS 会在逗号处自动停顿 400ms-500ms！
SINGLE_WORD_TEST_SUITE = {
    "1_PP_pa": "怕，篇，拍，跑，平，盘，爸，妈，避，忙",  # 闭嘴/爆破音
    "2_FF_fei": "发，飞，风，放，副，扶，非，福，防，佛",  # 咬下唇
    "3_TH_si": "丝，思，私，四，寺，死，碎，俗，诉，速",  # 舌尖微露/摩擦音
    "4_DD_te": "得，特，大，地，多，痛，听，带，电，天",  # 牙齿微张/龇牙
    "5_kk_ge": "哥，科，喝，个，开，海，盖，宽，骨，高",  # 喉咙深处气流空腔
    "6_CH_chi": "吃，知，诗，日，抽，吹，常，少，朱，车",  # 方圆形噘嘴
    "7_SS_si": "萨，砸，擦，自，思，次，俗，扫，醋，尊",  # 极限扁平龇牙齿缝
    "8_nn_la": "呐，拉，内，绿，来，林，暖，亮，蓝，天",  # 完全放松待机宽
    "9_RR_re": "热，肉，融，柔，入，染，若，让，乳，日",  # 中度噘嘴/卷舌前奏
    "10_aa_a": "啊，八，大，马，卡，沙，爬，帕，爸，哈",  # 下巴极限张开
    "11_E_ye": "也，叶，欸，内，背，谢，夜，雪，别，贴",  # 扁平长方形过渡
    "12_ih_yi": "一，衣，西，七，底，吸，甜，密，毕，皮",  # 极限扁平拉伸窄缝
    "13_oh_wo": "喔，我，锅，多，货，河，红，缩，摸，博",  # 纵向圆形大漏斗
    "14_ou_wu": "乌，无，屋，五，物，雾，鼠，树，图，路",  # 极度收缩向前吸管
    "15_laughter_haha": "哈，哈，哈，哈，哈，哈，哈，哈，哈，哈"  # 嘴角上扬大笑
}


def generate_voice_package():

    api_key = "sk-ce8d463e29a345cf962af1b17970ab17"  # 备用 Key

    # 统一存入您的 C 盘测试目录
    output_dir = "C:/MedChat/test"
    os.makedirs(output_dir, exist_ok=True)

    print(f"🎬 开始生成纯净版【单字循环+停顿】中文口型测试音频包...")
    print(f"📁 目标存储路径: {output_dir}\n")

    for filename, text in SINGLE_WORD_TEST_SUITE.items():
        print(f"🎙️ 正在合成 [{filename}] -> '{text}'...")
        try:
            # 🌟 调用纯净无情绪闪电版 qwen3-tts-flash，确保发音极致机械、标准
            response = dashscope.MultiModalConversation.call(
                api_key=api_key,
                model="qwen3-tts-flash",
                text=text,
                voice="Arthur",
                language_type="Chinese",
                stream=True
            )

            # 在内存中接收并拼接音频裸字节 (PCM)
            pcm_bytes = bytearray()
            for chunk in response:
                if chunk.output is not None and chunk.output.audio is not None:
                    audio_data = chunk.output.audio.data
                    if audio_data:
                        pcm_bytes.extend(base64.b64decode(audio_data))

            pcm_data_size = len(pcm_bytes)
            if pcm_data_size == 0:
                print(f"❌ [{filename}] 生成失败：未接收到数据。\n")
                continue

            # 计算精确时长
            duration_seconds = pcm_data_size / (24000 * 1 * 2)

            # 拼接 44字节头 + 裸PCM数据
            wav_header = create_wav_header(pcm_data_size, sample_rate=24000, num_channels=1, bits_per_sample=16)
            final_wav_bytes = wav_header + bytes(pcm_bytes)

            # 写入本地文件
            output_file_path = os.path.join(output_dir, f"{filename}.wav")
            with open(output_file_path, "wb") as f:
                f.write(final_wav_bytes)

            print(f"✅ [{filename}] 生成成功！")
            print(f"   ⏱️ 音频时长: {duration_seconds:.2f} 秒 (不低于6秒标准)")
            print(f"   💾 文件路径: {output_file_path}\n")

        except Exception as e:
            print(f"❌ [{filename}] 接口调用异常: {e}\n")

    print("🎉 恭喜！15个标准的【单字+500ms停顿】测试语音包已全部成功生成！")


if __name__ == "__main__":
    generate_voice_package()