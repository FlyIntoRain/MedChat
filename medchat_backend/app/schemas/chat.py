# Pydantic 数据验证模型（对应前端传来的JSON）
from typing import Optional

from pydantic import BaseModel

from typing import List, Dict, Any

class ChatRequest(BaseModel):
    # session_id 用于区分不同医生或不同次训练的对话上下文
    session_id: str = "default_session"
    message: Optional[str] = None
    scene_key: str

class ChatResponse(BaseModel):
    reply: str
    status: str = "success"
    audio_path: Optional[str] = None


    # 新增：场景列表的响应模型
class SceneItem(BaseModel):
    scene_key: str
    scene_name: str
    goal: str
    sort: int

class ScenarioItem(BaseModel):
    scenario_key: str
    scenario_name: str
    scenes: List[SceneItem]

class ScenesResponse(BaseModel):
    status: str = "success"
    data: List[ScenarioItem]

class AudioRequest(BaseModel):
    session_id: str
    scene_key: str
    audio_base64: str

class AudioResponse(BaseModel):
    status: str
    recognized_text: str
    recognized_feel: Optional[str] = None
    reply: str
    audio_path: Optional[str] = None
    reply_base64: str

class AdviceResponse(BaseModel):
    status: str = "success"
    advice: str