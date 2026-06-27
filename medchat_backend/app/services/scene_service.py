from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models.scene_models import ScenarioScene, Scenario


async def get_scene_config(scene_key: str) -> dict:
    """获取单个场景的完整配置（患者基本信息 + 当前场景Prompt等）"""
    async with AsyncSessionLocal() as session:
        # 查询场景
        stmt = select(ScenarioScene).where(ScenarioScene.scene_key == scene_key)
        result = await session.execute(stmt)
        scene = result.scalar_one_or_none()

        if not scene:
            raise Exception(f"场景不存在: {scene_key}")

        # 查询所属剧本
        stmt2 = select(Scenario).where(Scenario.id == scene.scenario_id)
        result2 = await session.execute(stmt2)
        scenario = result2.scalar_one_or_none()

        if not scenario:
            raise Exception("所属剧本不存在")

        return {
            "patient_basic": scenario.patient_basic,
            "patient_prompt": scene.patient_prompt,
            "scoring_rule": scene.scoring_rule,
            "active_items": scene.active_items,
            "patient_education_level": scene.patient_education_level or "低",
        }


async def get_all_scenarios_with_scenes(scene_key: str = None) -> list:
    async with AsyncSessionLocal() as session:
        # 1. 查询剧本
        stmt = select(Scenario).where(Scenario.is_active == True)

        # 如果传了参数，过滤剧本
        if scene_key:
            stmt = stmt.join(ScenarioScene).where(ScenarioScene.scene_key == scene_key)

        result = await session.execute(stmt)
        # 注意：使用了 join 建议加上 .unique()
        scenarios = result.scalars().unique().all()

        output = []
        for scenario in scenarios:
            # 2. 查询场景
            stmt2 = select(ScenarioScene).where(
                ScenarioScene.scenario_id == scenario.id
            )

            # 如果传了参数，过滤场景列表
            if scene_key:
                stmt2 = stmt2.where(ScenarioScene.scene_key == scene_key)

            stmt2 = stmt2.order_by(ScenarioScene.sort)
            result2 = await session.execute(stmt2)
            scenes = result2.scalars().all()

            if scenes:
                output.append({
                    "scenario_key": scenario.scenario_key,
                    "scenario_name": scenario.scenario_name,
                    "scenes": [
                        {
                            "scene_key": s.scene_key,
                            "scene_name": s.scene_name,
                            "goal": s.goal,
                            "sort": s.sort,
                            "patient_education_level": s.patient_education_level
                        }
                        for s in scenes
                    ]
                })

        return output