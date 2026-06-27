# llm_service.py
# 业务逻辑（调用大模型、组装上下文）
# 包含：医学缩写/收窄中文词库的黑话检测 + 规则层 + 大模型评分
import asyncio
import json
import re
from typing import AsyncGenerator
from openai import AsyncOpenAI
from app.core.config import settings
from app.core.redis_client import redis_pool
from app.services.scene_service import get_scene_config

# 初始化异步 LLM 客户端
llm_client = AsyncOpenAI(api_key=settings.LLM_API_KEY, base_url=settings.LLM_BASE_URL)

# ---------- 阶段元数据 ----------
STAGE_META = {
    "preparation":     {"label": "准备阶段",     "items": list(range(1, 6))},
    "info_collection": {"label": "信息收集阶段",  "items": list(range(6, 16))},
    "info_giving":     {"label": "信息给予阶段",  "items": list(range(16, 20))},
    "understanding":   {"label": "理解患者阶段",  "items": list(range(20, 24))},
    "ending":          {"label": "结束阶段",      "items": list(range(24, 26))},
}

# ---------- 第19条：医学黑话检测 ----------
def _jargon(word):
    return r'(?<![A-Za-z])' + word + r'(?![A-Za-z])'

MEDICAL_JARGON_TERMS = [
    'BP', 'HR', 'RR', 'SpO2', 'BMI',
    'WBC', 'RBC', 'Hb', 'PLT', 'HCT', 'MCV', 'MCH', 'MCHC',
    'ALT', 'AST', 'TBIL', 'DBIL', 'ALB', 'TP', 'GLU', 'Cr', 'BUN', 'UA',
    'HbA1c', 'CRP', 'PCT', 'ESR', 'INR', 'PT', 'APTT', 'DDimer', 'FIB',
    'CT', 'MRI', 'PET', 'DR', 'US', 'ECG', 'EEG', 'DSA',
    'COPD', 'HTN', 'DM', 'CAD', 'AMI', 'CHF', 'AF', 'PE', 'DVT',
    'AKI', 'CKD', 'UTI', 'GERD', 'IBS', 'IBD', 'ARDS', 'SIRS',
    'NSAID', 'PPI', 'ACEI', 'ARB', 'CCB', 'Statin', 'IV', 'IM', 'PO',
    'QD', 'BID', 'TID', 'QID', 'PRN', 'STAT',
]

CHINESE_JARGON = [
    'CT平扫', '增强CT', '核磁共振',
    '支气管镜', '腰椎穿刺', '骨髓穿刺', '心导管', '胃镜', '肠镜',
    '糖化血红蛋白', '肾小球滤过率', '肿瘤标志物', '凝血功能', '炎症指标',
    '慢性阻塞性肺疾病', '心肌梗死', '心力衰竭', '心律失常', '肺栓塞',
    '深静脉血栓', '急性肾损伤', '脑梗死',
    '靶向治疗', '免疫治疗', '化疗', '放疗', '支架置入', '心脏搭桥',
    '叩诊', '听诊', '视诊', '触诊',
    '病理', '活检', '穿刺活检', '造影', '血管造影',
    '出院小结', '入院诊断', '出院诊断',
]

_en_patterns = sorted([_jargon(t) for t in MEDICAL_JARGON_TERMS], key=len, reverse=True)
_zh_patterns = [re.escape(t) for t in sorted(CHINESE_JARGON, key=len, reverse=True)]
MEDICAL_JARGON_PATTERNS = _en_patterns + _zh_patterns
_JARGON_REGEX = re.compile('|'.join(MEDICAL_JARGON_PATTERNS), re.IGNORECASE)

_EXPLAIN_PATTERNS = [
    r'就是', r'也就是', r'简单(来)?说', r'通俗(一点)?',
    r'意思是', r'相当于', r'可以理解为', r'就像',
    r'好比', r'打个比方', r'说白了', r'换句话说',
    r'用(简单|通俗|大白)话',
]
_EXPLAIN_REGEX = re.compile('|'.join(_EXPLAIN_PATTERNS))

_PATIENT_ASK_PATTERNS = [
    r'什么意思', r'啥意思', r'是什么', r'啥是',
    r'听不懂', r'不明白', r'没听懂', r'不知道',
    r'能解释', r'什么叫', r'啥叫', r'[？?]',
]
_PATIENT_ASK_REGEX = re.compile('|'.join(_PATIENT_ASK_PATTERNS))
_MIN_EXPLAIN_LEN = 12


def _is_explained(jargon_word: str, doctor_text: str,
                  next_patient_text: str, next_doctor_text: str) -> bool:
    def _has_substance(text: str) -> bool:
        m = _EXPLAIN_REGEX.search(text)
        if not m:
            return False
        return len(text[m.end():].strip()) >= _MIN_EXPLAIN_LEN

    idx = doctor_text.lower().find(jargon_word.lower())
    if idx == -1:
        return False

    after_jargon = doctor_text[idx + len(jargon_word):]
    if _has_substance(after_jargon[:60]):
        return True

    patient_asked = bool(_PATIENT_ASK_REGEX.search(next_patient_text))
    if not patient_asked and _has_substance(next_doctor_text[:120]):
        return True
    if patient_asked and _has_substance(next_doctor_text[:120]):
        return True

    return False


def detect_item19_jargon(history: list) -> dict:
    violations = []
    explained_words: set = set()
    turns = [(i, msg.get("role", ""), msg.get("content", "")) for i, msg in enumerate(history)]

    for pos, (i, role, text) in enumerate(turns):
        if role != "user":
            continue
        found = _JARGON_REGEX.findall(text)
        if not found:
            continue

        next_patient_text = ""
        next_doctor_text  = ""
        for _, r, c in turns[pos + 1:]:
            if r == "assistant" and not next_patient_text:
                next_patient_text = c
            elif r == "user" and not next_doctor_text:
                next_doctor_text = c
            if next_patient_text and next_doctor_text:
                break

        unexplained = []
        for w in sorted(set(found)):
            if w.lower() in explained_words:
                continue
            if _is_explained(w, text, next_patient_text, next_doctor_text):
                explained_words.add(w.lower())
            else:
                unexplained.append(w)

        if unexplained:
            violations.append({
                "turn":             i,
                "text":             text,
                "jargon":           unexplained,
                "patient_response": next_patient_text,
                "doctor_followup":  next_doctor_text,
            })

    return {"triggered": len(violations) > 0, "violations": violations}


def detect_item1_greeting(history: list) -> dict:
    GREETING_PATTERNS = [r'您好', r'你好', r'先生', r'女士', r'阿姨', r'大爷', r'大叔', r'老人家']
    regex = re.compile('|'.join(GREETING_PATTERNS))
    for msg in history:
        if msg.get("role") == "user":
            text = msg.get("content", "")
            found = regex.findall(text)
            return {"triggered": len(found) > 0, "first_doctor_text": text, "matched": list(set(found))}
    return {"triggered": False, "first_doctor_text": "", "matched": []}


_ITEM12_COMMAND_PATTERNS = [
    r'你必须', r'你要去', r'你得去', r'你应该去', r'按我说的', r'听我的', r'马上去',
]


def detect_item12_commanding(history: list) -> dict:
    violations = []
    compiled = [re.compile(p, re.IGNORECASE) for p in _ITEM12_COMMAND_PATTERNS]
    for i, msg in enumerate(history):
        if msg.get("role") != "user":
            continue
        text = msg.get("content", "")
        phrases = []
        for cre in compiled:
            for m in cre.finditer(text):
                phrases.append(m.group(0))
        if phrases:
            violations.append({"turn": i, "text": text, "matched_phrases": sorted(set(phrases))})
    return {"triggered": len(violations) > 0, "violations": violations}


def _doctor_turn_indices(history: list) -> list:
    return [i for i, m in enumerate(history) if m.get("role") == "user"]


def run_all_rule_checks(history: list, patient_education_level: str = "低") -> dict:
    item1  = detect_item1_greeting(history)
    item12 = detect_item12_commanding(history)
    item19 = detect_item19_jargon(history)

    force_zero_items = []
    if item12["triggered"]:
        force_zero_items.append(12)
    low_education = patient_education_level in ("低", "low", "初中及以下")
    if item19["triggered"] and low_education:
        force_zero_items.append(19)

    lines = ["【规则层自动扫描结果（请严格参照以下证据进行评分）】\n"]
    lines.append('[得分] 第1条：有礼貌称呼' if item1["triggered"] else f'[扣分] 第1条：无礼貌称呼 "{item1["first_doctor_text"]}"')
    lines.append('[扣分] 第12条：命令式/诱导式提问，强制0分' if item12["triggered"] else '[得分] 第12条：无命令式提问')

    if item19["triggered"]:
        unexp_str = "、".join(sorted(set(w for v in item19["violations"] for w in v["jargon"])))
        if low_education:
            lines.append(f'[扣分] 第19条：以下专业词未经解释，强制0分：{unexp_str}')
        else:
            lines.append(f'[警告] 第19条：以下专业词未经解释（患者文化程度非低，不强制0分）：{unexp_str}')
    else:
        lines.append('[得分] 第19条：所有专业词均已通俗解释或未使用专业词，请勿以此扣分。')

    return {
        "force_zero_items": force_zero_items,
        "evidence_block":   '\n'.join(lines),
        "item12":           item12,
        "item19":           item19,
    }


# ========================================
#          核心业务函数
# ========================================

async def get_chat_response(session_id: str, user_message: str, scene_key: str) -> AsyncGenerator[str, None]:
    print(f"开始LLM")
    redis_key = f"chat_history:{session_id}:{scene_key}"

    history_str = await redis_pool.get(redis_key)
    if history_str:
        messages = json.loads(history_str)
    else:
        scene_data = await get_scene_config(scene_key)
        system_prompt = f"""
        {scene_data['patient_basic']}

        【当前场景设定】
        {scene_data['patient_prompt']}

        【行为要求】
        - 只用口语回答
        - 简短自然
        - 医生问什么答什么
        - 不主动扩展
        - 不使用医学术语
        - 严禁输出任何括号内容，不得用（）或()描述情绪、动作或状态，只输出说话的文字本身
        
        【核心动作要求】
        你必须根据医生说的话和你当下的状态，在【你回复的第一句话的最开头】输出一个动作标签，格式为：[animation:动作键名]，然后再输出你要说的话。
        
        动作键名及其触发条件严格限制为以下 4 个：
        1. `hello`  : 当医生主动向你问好、打招呼或指引时使用（如“你好”、“请坐”等）。
        2. `sayno`  : 当医生说“头疼不疼”、“有没有头痛”或询问你不符合的病症时使用。
                     注意：你的真实病症是【胸痛】，你并没有头痛！因此当医生问你头疼时，你必须用此动作否定，并回答你头不疼，而是胸口疼得厉害。
        3. `pain`   : 当你在向医生描述、倾诉你的病情、身体难受、或者表达极度痛苦、虚弱时使用（如“我胸口疼”、“疼得要命”、“憋得慌”等）。
        4. `stable` : 处于上述情况之外的其他普通对话、日常问答、或倾听医生说话时使用。
        
        【输出格式 Few-Shot 示例】
        - 医生说：“你好，王先生，我是王医生，请坐。”
          你回答：“[animation:hello]王医生您好。”
        
        - 医生说：“你现在头疼不疼？”
          你回答：“[animation:sayno]王医生，我不头疼，就是胸口这里疼得直发毛。”
          
        - 医生说：“你现在胸口感觉怎么样？”
          you回答：“[animation:pain]郑医生，我疼得有点受不了了，一阵一阵的绞着疼，憋气得很。”
          
        - 医生说：“你平时抽烟吗？”
          你回答：“[animation:stable]抽的，有三十来年了，一天能抽个两包。”
        """
        messages = [{"role": "system", "content": system_prompt}]

    messages.append({"role": "user", "content": user_message})

    print(f"====== 当前请求的 Session ID: {session_id} ======")
    print("====== 最终发给 AI 的内容 ======\n", json.dumps(messages, indent=2, ensure_ascii=False))

    response = await llm_client.chat.completions.create(
        model="deepseek-chat",
        messages=messages,
        temperature=0.7,
        max_tokens=150,
        stream=True
    )

    full_reply = ""
    sentence_buffer = ""
    split_pattern = re.compile(r"([，。！？；,\.!\?;])")
    anim_pattern = re.compile(r"^\[animation:(\w+)\]")
    current_animation = "stable"  # 默认动作
    anim_extracted = False  # 是否已成功提取动作

    async for chunk in response:
        token = chunk.choices[0].delta.content or ""
        if not token:
            continue

        full_reply += token
        sentence_buffer += token

        if not anim_extracted:
            match = anim_pattern.match(sentence_buffer)
            if match:
                current_animation = match.group(1)  # 拿到动作键名（如 chest_pain）
                prefix_len = len(match.group(0))
                # 核心：在内存中将 [animation:xxx] 前缀彻底剥离，防止被大声读出来
                sentence_buffer = sentence_buffer[prefix_len:]
                full_reply = full_reply[prefix_len:]
                anim_extracted = True
                print(f"🎬 [AI 成功派遣动作]: {current_animation}")
            elif "]" in sentence_buffer:
                # 容错：如果大模型吐出了 ] 符号但没匹配上格式，强行设为已处理，防止无限等待
                anim_extracted = True

        parts = split_pattern.split(sentence_buffer)
        if len(parts) > 1:
            i = 0
            while i < len(parts) - 1:
                sentence_to_yield = parts[i] + parts[i + 1]
                if sentence_to_yield.strip():
                    yield sentence_to_yield, current_animation
                i += 2
            sentence_buffer = parts[-1]

    if sentence_buffer.strip():
        yield sentence_buffer, current_animation

    messages.append({"role": "assistant", "content": full_reply})
    if len(messages) > 51:
        messages = [messages[0]] + messages[-20:]

    await redis_pool.setex(redis_key, 3600, json.dumps(messages))


async def clear_chat_history(session_id: str, scene_key: str):
    redis_key = f"chat_history:{session_id}:{scene_key}"
    await redis_pool.delete(redis_key)
    return True


def _get_stage(item_num: int) -> str:
    if item_num <= 5:  return "preparation"
    if item_num <= 15: return "info_collection"
    if item_num <= 19: return "info_giving"
    if item_num <= 23: return "understanding"
    return "ending"


# ========================================
#          阶段报告构建
# ========================================

def _build_stage_report(
    filtered_details: list,
    stage_comments: dict,
    stage_evidence: dict,
    command_violations: list,
    jargon_violations: list,
    active_items: list,
) -> list:
    """
    聚合每阶段的得分、原话证据、AI评价，生成前端直接渲染的 stage_report。

    证据分两层：
      - 规则层硬证据（第12/19条）：带原话，直接插入对应阶段
      - 大模型软证据：从 stage_evidence 取，带原话
    缺失型扣分（无原话可引用）：不进入证据，由 stage_comments 评价覆盖
    """
    by_stage: dict[str, list] = {k: [] for k in STAGE_META}
    for item in filtered_details:
        s = item.get("stage")
        if s in by_stage:
            by_stage[s].append(item)

    # 规则层硬证据：第12条 → info_collection；第19条 → info_giving
    hard_evidence: dict[str, list] = {k: [] for k in STAGE_META}
    for v in command_violations:
        phrases = "、".join(v.get("matched_phrases", []))
        orig = v.get("text", "")[:60]
        hard_evidence["info_collection"].append(
            f'[扣分] 第12条 [原话] "{orig}..." → 命令式/诱导式提问（{phrases}）'
        )
    for v in jargon_violations:
        jargon = "、".join(v.get("jargon", []))
        orig = v.get("text", "")[:60]
        hard_evidence["info_giving"].append(
            f'[扣分] 第19条 [原话] "{orig}..." → 使用专业术语未通俗解释（{jargon}）'
        )

    report = []
    for stage_key, meta in STAGE_META.items():
        enabled = [it for it in by_stage[stage_key] if it["item"] in active_items]
        got     = sum(it["score"] for it in enabled)
        total   = len(enabled)
        display_score = f"{got}/{total}" if total > 0 else "0/0"

        evidence = list(hard_evidence[stage_key])
        for ev in stage_evidence.get(stage_key, []):
            icon     = "[扣分]" if ev.get("type") == "bad" else "[得分]"
            quote    = ev.get("quote", "")
            reason   = ev.get("reason", "")
            item_num = ev.get("item", "")
            if quote:
                evidence.append(f'{icon} 第{item_num}条 [原话] "{quote}" → {reason}')

        report.append({
            "stage":         stage_key,
            "label":         meta["label"],
            "display_score": display_score,
            "key_evidence":  evidence,
            "ai_comment":    stage_comments.get(stage_key, ""),
        })

    return report


# ========================================
#          评分主函数
# ========================================

async def evaluate_dialogue(history: list, scene_key: str) -> dict:
    """完整评分函数 v3.0"""
    scene_data = await get_scene_config(scene_key)
    if not scene_data:
        raise ValueError(f"未找到场景配置: {scene_key}")

    try:
        active_items = json.loads(scene_data["active_items"])
    except Exception:
        active_items = []

    raw_edu = scene_data.get("patient_education_level") or "低"
    patient_education_level = str(raw_edu).strip() or "低"
    rule_results = run_all_rule_checks(history, patient_education_level)
    active_items_str = ",".join(map(str, active_items))

    prompt = f"""
对话内容：{json.dumps(history, ensure_ascii=False)}

{rule_results["evidence_block"]}

你是专业的医患沟通技能评分师，严格依据**SEGUE 医患沟通技能评价量表（25题，0/1计分）**进行客观评分。

【本场景启用评分项】
仅评估以下条目：{active_items_str}

【强制规则】
{rule_results["force_zero_items"]} 这些条目必须判0分。

【场景评分要求】
{scene_data.get('scoring_rule', '')}

二、5大维度与25条评分条目
【维度1：准备（5题，满分5分）】
1. 有礼貌地称呼病人
2. 说明此次问诊的理由（了解情况、诊断、治疗、汇报上级等）
3. 介绍问诊和查体的过程与顺序
4. 自我介绍，建立信任关系
5. 保护病人隐私，尊重病人选择权与隐私权

【维度2：信息收集（10题，满分10分）】
6. 让病人主动讲述对健康问题/疾病发展的看法
7. 系统询问影响疾病的物理、生理因素
8. 系统询问影响疾病的社会、心理、情感因素
9. 与病人讨论既往治疗经过与保健措施
10. 讨论疾病对病人生活质量的影响
11. 讨论健康生活方式与疾病预防措施
12. 避免诱导性提问/命令式提问
13. 给病人说话时间与机会，不随意打断
14. 用心倾听，有正向语言或非语言反馈
15. 核实、澄清所获取的信息，确保准确

【维度3：信息给予（4题，满分4分）】
16. 解释诊断、检查、操作的依据与理由
17. 告知病人体检、化验结果与诊断情况
18. 鼓励病人提问，安慰、鼓励病人
19. 根据病人理解能力调整表达，避免或解释专业术语

【维度4：理解患者（4题，满分4分）】
20. 认同病人努力，感谢病人配合
21. 体察病人暗示，与病人达成默契
22. 表达关心、共情，让病人感到温暖与信心
23. 始终保持尊重的语气

【维度5：结束（2题，满分2分）】
24. 询问病人是否还有其他问题需要探讨
25. 明确说明下一步诊治方案与安排

三、输出要求
必须严格按照以下 JSON 格式输出，不得修改结构，不得添加额外文字：
{{
"score_details": [
    {{"item": 1,  "description": "有礼貌地称呼病人",           "score": 0}},
    {{"item": 2,  "description": "说明此次问诊的理由",          "score": 0}},
    {{"item": 3,  "description": "介绍问诊和查体的过程",         "score": 0}},
    {{"item": 4,  "description": "自我介绍，建立信任关系",       "score": 0}},
    {{"item": 5,  "description": "保护病人隐私，尊重选择权",     "score": 0}},
    {{"item": 6,  "description": "让病人讲述对疾病的看法",       "score": 0}},
    {{"item": 7,  "description": "系统询问物理/生理因素",        "score": 0}},
    {{"item": 8,  "description": "系统询问社会/心理/情感因素",   "score": 0}},
    {{"item": 9,  "description": "讨论既往治疗经过",             "score": 0}},
    {{"item": 10, "description": "讨论疾病对生活的影响",         "score": 0}},
    {{"item": 11, "description": "讨论健康生活方式/疾病预防",    "score": 0}},
    {{"item": 12, "description": "避免诱导性提问/命令式提问",    "score": 0}},
    {{"item": 13, "description": "给病人说话时间，不打断",       "score": 0}},
    {{"item": 14, "description": "用心倾听，有正向反馈",         "score": 0}},
    {{"item": 15, "description": "核实/澄清信息",                "score": 0}},
    {{"item": 16, "description": "解释检查/诊断依据",            "score": 0}},
    {{"item": 17, "description": "告知检查结果与诊断",           "score": 0}},
    {{"item": 18, "description": "鼓励提问，安慰病人",           "score": 0}},
    {{"item": 19, "description": "用通俗语言，避免专业术语",     "score": 0}},
    {{"item": 20, "description": "认同病人努力，感谢配合",       "score": 0}},
    {{"item": 21, "description": "体察病人暗示，达成默契",       "score": 0}},
    {{"item": 22, "description": "表达关心、共情",               "score": 0}},
    {{"item": 23, "description": "始终保持尊重语气",             "score": 0}},
    {{"item": 24, "description": "询问病人是否有其他问题",       "score": 0}},
    {{"item": 25, "description": "说明下一步诊治方案",           "score": 0}}
],
"stage_comments": {{
    "preparation":     "准备阶段评价，100字以内，说明整体表现、缺失项、改进建议",
    "info_collection": "信息收集阶段评价，100字以内",
    "info_giving":     "信息给予阶段评价，100字以内",
    "understanding":   "理解患者阶段评价，100字以内",
    "ending":          "结束阶段评价，100字以内"
}},
"stage_evidence": {{
    "preparation":     [],
    "info_collection": [],
    "info_giving":     [],
    "understanding":   [],
    "ending":          []
}}
}}

【stage_evidence 填写规则】
每条证据格式：{{"type": "bad或good", "item": 条目编号, "quote": "医生原话截取，30字以内", "reason": "问题或亮点简短说明"}}

填写要求：
- 本场景启用的每一个条目都必须填写证据，不得遗漏
- 得1分（亮点）：type填"good"，从医生发言中截取最能体现该条目做得好的原话
- 得0分（扣分）且有原话可引用：type填"bad"，从医生发言中截取最能体现该条目问题的原话
- 得0分（扣分）但属于缺失型（医生全程没有做该动作，无原话可引用）：quote填空字符串""，reason说明缺失原因，此条不会出现在关键证据里
- quote 只能引用对话中 role 为 "user"（医生）的发言，严禁引用 role 为 "assistant"（病人）的发言
- quote 必须是医生原话的真实截取，不得编造、改写或总结
- 第12、19条已由规则层处理，不需要在此重复填写
"""

    response = await llm_client.chat.completions.create(
        model="deepseek-chat",
        messages=[
            {"role": "system", "content": "你是严谨的医学沟通评分专家"},
            {"role": "user",   "content": prompt}
        ],
        response_format={"type": "json_object"},
        temperature=0.3,
    )

    result = json.loads(response.choices[0].message.content)

    # ---------- 后处理：强制0分 + 过滤非启用条目 ----------
    filtered_details = []
    for item in result.get("score_details", []):
        if item["item"] not in active_items:
            continue
        if item["item"] in rule_results["force_zero_items"]:
            item["score"] = 0
        item["stage"] = _get_stage(item["item"])
        filtered_details.append(item)

    total_score = sum(item.get("score", 0) for item in filtered_details)
    max_score   = len(active_items) if active_items else 1

    # ---------- 规则层违规记录（仅用于构建证据，不再单独返回） ----------
    item12 = rule_results.get("item12", {"triggered": False, "violations": []})
    command_violations = item12.get("violations", []) if item12["triggered"] else []

    item19 = rule_results.get("item19") or detect_item19_jargon(history)
    jargon_violations = item19.get("violations") or []

    # ---------- 构建 stage_report ----------
    stage_report = _build_stage_report(
        filtered_details=filtered_details,
        stage_comments=result.get("stage_comments", {}),
        stage_evidence=result.get("stage_evidence", {}),
        command_violations=command_violations,
        jargon_violations=jargon_violations,
        active_items=active_items,
    )

    return {
        "total_score":             float(total_score),
        "display_score":           f"{total_score}/{max_score}",
        "patient_education_level": patient_education_level,
        "score_details":           filtered_details,
        "stage_report":            stage_report,
        "command_violations":      command_violations,
        "jargon_violations":       jargon_violations,
    }


async def get_doctor_advice_stream(session_id: str, scene_key: str, user_message: str = None) -> AsyncGenerator[str, None]:
    """流式版的 AI 助手建议：逐句 yield，最后把完整建议存入 Redis"""
    advice_key = f"advice_history:{session_id}:{scene_key}"
    redis_key = f"chat_history:{session_id}:{scene_key}"

    history_str = await redis_pool.get(redis_key)
    consultation_history = json.loads(history_str) if history_str else []

    scene_data = await get_scene_config(scene_key)

    advice_history_str = await redis_pool.get(advice_key)
    if advice_history_str:
        advice_messages = json.loads(advice_history_str)
    else:
        # ====== 这部分和原函数完全一样，直接复制 ======
        try:
            active_items = json.loads(scene_data.get("active_items", "[]"))
        except Exception:
            active_items = []

        ALL_ITEMS = {
            1:  "有礼貌地称呼病人",
            2:  "说明此次问诊的理由",
            3:  "介绍问诊和查体的过程与顺序",
            4:  "自我介绍，建立信任关系",
            5:  "保护病人隐私，尊重选择权",
            6:  "让病人主动讲述对疾病的看法",
            7:  "系统询问物理/生理因素（症状特征、诱发缓解、伴随症状等）",
            8:  "系统询问社会/心理/情感因素",
            9:  "讨论既往治疗经过与保健措施",
            10: "讨论疾病对生活质量的影响",
            11: "讨论健康生活方式与疾病预防",
            12: "避免诱导性/命令式提问",
            13: "给病人说话时间，不随意打断",
            14: "用心倾听，有正向反馈",
            15: "核实、澄清所获取的信息",
            16: "解释诊断、检查、操作的依据",
            17: "告知检查结果与诊断情况",
            18: "鼓励病人提问，安慰鼓励病人",
            19: "根据病人理解能力调整表达，避免专业术语",
            20: "认同病人努力，感谢配合",
            21: "体察病人暗示，与病人达成默契",
            22: "表达关心、共情",
            23: "始终保持尊重的语气",
            24: "询问病人是否还有其他问题",
            25: "明确说明下一步诊治方案",
        }

        active_items_desc = "\n".join(
            f"  第{i}条：{ALL_ITEMS[i]}" for i in active_items if i in ALL_ITEMS
        )

        system_prompt = f"""你是一位经验丰富的医学沟通培训专家，正在旁观一位医生学员与模拟患者的问诊对话。

【场景背景】
{scene_data.get('patient_basic', '')}
{scene_data.get('patient_prompt', '')}

【本场景需要覆盖的评分条目】
{active_items_desc}

【你的任务】
结合对话历史、尚未覆盖的评分条目、以及当前违规提醒，给出下一步最优先的行动建议。如果【当前规则检测结果】中存在专业术语违规提醒，必须在➤ 注意事项中明确告知医生，不得遗漏。

【输出格式】
按以下结构输出，总字数不超过180字：
➤ 建议方向：（说明应该往哪个评分条目/维度继续问，优先选尚未覆盖的条目）
➤ 参考话术：（给出1~2句医生可以直接说的口语示例）
➤ 注意事项：（如有当前违规或风险，一句话提醒；没有则省略此项）

注意：
- 优先引导医生覆盖还没有体现的评分条目
- 话术要口语化、自然，不要出现评分条目的编号和专业术语
- 不要评价医生之前说得对不对，只给正向的下一步建议

【绝对禁止】
- 禁止透露、暗示、引用任何病人的症状、诊断、病情细节
- 禁止说"可以引出XX症状"或"病人有XX问题"之类的话
- 禁止根据病人回答推断病情后再提示医生
- 参考话术必须是通用问法，不能针对本病例的具体情况
- 你自己的回复中也禁止使用医学专业术语，包括但不限于：造影、CT、核磁、支架、活检等，如需提及检查类操作，用"相关检查"或"进一步检查"代替

【错误示例】
❌ "可以问病人搬重物后有没有加重"（暗示了病情）
❌ "引出XX症状"（剧透）
❌ "病人提到了XX，所以你可以继续问……"（转述病人回答）

【正确示例】
✅ "➤ 建议方向：还没有询问诱发和缓解因素，属于物理/生理因素的一部分"
✅ "➤ 参考话术：'您有没有注意到，什么情况下会让您感觉好一些，或者更不舒服？'"
"""
        advice_messages = [{"role": "system", "content": system_prompt}]
        # ====== 复制部分结束 ======

    consultation_context = f"【当前最新问诊记录】\n{json.dumps(consultation_history, ensure_ascii=False, indent=2)}\n\n"

    if user_message:
        jargon_check = detect_item19_jargon([{"role": "user", "content": user_message}])
        if jargon_check["triggered"]:
            jargon_words = "、".join(
                w for v in jargon_check["violations"] for w in v["jargon"]
            )
            jargon_hint = f"\n\n【系统提示】学员本次提问使用了专业术语：{jargon_words}，请在建议中提醒学员注意向患者用通俗语言解释这些词语。"
        else:
            jargon_hint = ""

        full_user_message = consultation_context + f"【学员提问】\n{user_message}" + jargon_hint
    else:
        full_user_message = consultation_context + "请根据当前问诊进展，给出下一步提问方向和话术建议。"

    advice_messages.append({"role": "user", "content": full_user_message})

    # ====== 以下是流式部分，与原函数不同 ======
    response = await llm_client.chat.completions.create(
        model="deepseek-chat",
        messages=advice_messages,
        temperature=0.5,
        max_tokens=400,
        stream=True,
    )

    full_reply = ""
    sentence_buffer = ""
    split_pattern = re.compile(r"([\n，。！？；,\.!\?;])")

    async for chunk in response:
        token = chunk.choices[0].delta.content or ""
        if not token:
            continue

        full_reply += token
        sentence_buffer += token

        parts = split_pattern.split(sentence_buffer)
        if len(parts) > 1:
            i = 0
            while i < len(parts) - 1:
                sentence_to_yield = parts[i] + parts[i + 1]
                if sentence_to_yield.strip():
                    yield sentence_to_yield
                i += 2
            sentence_buffer = parts[-1]

    if sentence_buffer.strip():
        yield sentence_buffer

    advice_messages.append({"role": "assistant", "content": full_reply})

    try:
        await asyncio.shield(redis_pool.setex(advice_key, 3600, json.dumps(advice_messages)))
    except asyncio.CancelledError:
        pass