from sqlalchemy import Column, Integer, String, Text, Boolean, ForeignKey
from app.models.record import Base


class Scenario(Base):
    __tablename__ = "scenarios"

    id = Column(Integer, primary_key=True, index=True)
    scenario_key = Column(String(50), unique=True, nullable=False)
    scenario_name = Column(String(100), nullable=False)
    patient_basic = Column(Text, nullable=False)
    is_active = Column(Boolean, default=True)


class ScenarioScene(Base):
    __tablename__ = "scenario_scenes"

    id = Column(Integer, primary_key=True, index=True)
    scenario_id = Column(Integer, ForeignKey("scenarios.id"), nullable=False)

    scene_key = Column(String(50), unique=True, nullable=False)
    scene_name = Column(String(100), nullable=False)

    goal = Column(Text)
    patient_prompt = Column(Text)
    scoring_rule = Column(Text)
    active_items = Column(Text)
    patient_education_level = Column(String(20), default="低", nullable=False)

    sort = Column(Integer, default=0)