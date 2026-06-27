from sqlalchemy import Column, Integer, String, JSON, DateTime, Float
from sqlalchemy.ext.declarative import declarative_base
from datetime import datetime

Base = declarative_base()


class ConsultationRecord(Base):
    __tablename__ = "consultation_records"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String, index=True)
    doctor_id = Column(String, default="default_doctor")

    # 存储完整的对话数组 [ {"role":..., "content":...}, ... ]
    dialogue_history = Column(JSON)

    # SEGUE 评分结果
    total_score = Column(Float)
    # 详细反馈（存储各个维度的具体评价）
    feedback_json = Column(JSON)

    created_at = Column(DateTime, default=datetime.utcnow)