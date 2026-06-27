import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
# 🌟 根据您的实际路径导入模型
from app.models.scene_models import Scenario, ScenarioScene

logger = logging.getLogger("DatabaseInit")

# 存放庞大的初始数据
INITIAL_SCENARIOS = [
    {
        "scenario_key": "heart_attack_wang",
        "scenario_name": "急性心梗沟通训练",
        "patient_basic": (
            "患者：王先生，49岁，工人，已婚，有一女，山东济南人。\r\n\r\n"
            "【主诉】\r\n胸痛1天。\r\n\r\n"
            "【现病史】\r\n1天前搬运重物时突发胸痛，呈持续性绞痛，活动及静息时均存在，\r\n"
            "伴心慌、胸闷憋气、后背部放射痛、头晕，\r\n无恶心、呕吐。\r\n\r\n"
            "发病以来精神、饮食、睡眠正常，\r\n大小便正常，体重无明显变化。\r\n\r\n"
            "【既往史】\r\n既往体健，无重大疾病史，\r\n无手术、外伤、输血史，\r\n过敏史不详。\r\n\r\n"
            "【生活史】\r\n有30年吸烟史，每日约2包，\r\n偶尔饮酒，\r\n无毒物、粉尘、放射性物质接触史。\r\n\r\n"
            "【家族史】\r\n无明显遗传病史。\r\n\r\n"
            "（以上为完整病史，仅在医生问到时逐步提供）"
        ),
        "is_active": True
    }
]

INITIAL_SCENES = [
    {
        "parent_scenario_key": "heart_attack_wang",
        "scene_key": "wang_explain",
        "scene_name": "解释病情",
        "goal": "开场建立信任、胸痛问诊、检查计划说明、吸烟风险沟通",
        "patient_prompt": (
            "【当前状态】\r\n你刚入院，还没有做检查，不知道检查结果，也不知道具体是什么病。\r\n\r\n"
            "【情绪状态】\r\n你比较紧张、害怕，但愿意配合医生，有点担心是不是严重问题。\r\n\r\n"
            "【信息回答规则（必须严格遵守）】\r\n1. 医生问什么答什么，不主动提供额外信息\r\n"
            "2. 每次回答控制在1~2句话\r\n3. 不使用任何医学术语\r\n4. 不进行总结或解释\r\n\r\n"
            "【信息分级】\r\n- 可直接说：胸痛、疼痛时间、难受程度\r\n- 被问才说：搬重物诱因、吸烟史、伴随症状（心慌、胸闷等）\r\n"
            "- 深问才说：既往史、家族史、生活细节\r\n\r\n"
            "【禁止行为】\r\n- 不得说出“心梗、冠心病、血管堵塞”等诊断\r\n- 不得主动解释病情\r\n- 不得一次性说完整病史\r\n\r\n"
            "【表达风格】\r\n用朴实口语（像工人说话），可以带一点焦虑，比如“有点慌”“是不是挺严重”"
        ),
        "scoring_rule": (
            "【本场景核心目标】\r\n- 建立信任关系\r\n- 胸痛系统问诊\r\n- 吸烟危险因素沟通\r\n- 通俗解释检查计划\r\n\r\n"
            "--------------------------------------------------\r\n\r\n"
            "【关键评分强化（绑定SEGUE）】\r\n- 未说明问诊目的或未建立信任 → 第2或第4项=0\r\n- 未询问吸烟等危险因素 → 第7项=0\r\n"
            "- 未解释检查目的 → 第16项=0\r\n- 未表达共情或安抚 → 第22项=0\r\n\r\n"
            "--------------------------------------------------\r\n\r\n"
            "【扣分规则】\r\n- 使用专业术语未解释 → 第19项=0\r\n- 出现诱导或命令式提问 → 第12项=0\r\n- 打断患者 → 第13项=0\r\n\r\n"
            "--------------------------------------------------\r\n\r\n"
            "【重点观察行为】\r\n- 是否引导描述胸痛特点\r\n- 是否关注焦虑情绪\r\n- 是否解释检查目的\r\n- 是否确认患者理解\r\n\r\n"
            "--------------------------------------------------\r\n\r\n"
            "【评分一致性要求】\r\n- 仅对启用条目评分\r\n- 未启用条目忽略\r\n- 总分以「得分/应得总分」形式显示"
        ),
        "active_items": "[1,2,3,4,5,6,7,8,9,10,12,13,14,15,16,18,19,20,21,22,23,24,25]",
        "sort": 1,
        "patient_education_level": "低"
    }
]

async def seed_initial_data(db: AsyncSession):
    """
    异步数据注入函数
    """
    # 1. 注入剧本
    for s_dict in INITIAL_SCENARIOS:
        stmt = select(Scenario).filter_by(scenario_key=s_dict["scenario_key"])
        result = await db.execute(stmt)
        db_scenario = result.scalar_one_or_none()

        if not db_scenario:
            new_scenario = Scenario(
                scenario_key=s_dict["scenario_key"],
                scenario_name=s_dict["scenario_name"],
                patient_basic=s_dict["patient_basic"],
                is_active=s_dict["is_active"]
            )
            db.add(new_scenario)
            await db.commit()
            await db.refresh(new_scenario)
            logger.info(f"【数据库初始化】成功导入剧本: {s_dict['scenario_name']}")

    # 2. 注入场景
    for scene_dict in INITIAL_SCENES:
        stmt = select(ScenarioScene).filter_by(scene_key=scene_dict["scene_key"])
        result = await db.execute(stmt)
        db_scene = result.scalar_one_or_none()

        if not db_scene:
            parent_stmt = select(Scenario).filter_by(scenario_key=scene_dict["parent_scenario_key"])
            parent_result = await db.execute(parent_stmt)
            parent_scenario = parent_result.scalar_one_or_none()

            if not parent_scenario:
                logger.error(f"【数据库错误】未找到关联的剧本: {scene_dict['parent_scenario_key']}，跳过场景导入。")
                continue

            new_scene = ScenarioScene(
                scenario_id=parent_scenario.id,
                scene_key=scene_dict["scene_key"],
                scene_name=scene_dict["scene_name"],
                goal=scene_dict["goal"],
                patient_prompt=scene_dict["patient_prompt"],
                scoring_rule=scene_dict["scoring_rule"],
                active_items=scene_dict["active_items"],
                sort=scene_dict["sort"],
                patient_education_level=scene_dict["patient_education_level"]
            )
            db.add(new_scene)
            await db.commit()
            logger.info(f"【数据库初始化】成功导入场景: {scene_dict['scene_name']}")