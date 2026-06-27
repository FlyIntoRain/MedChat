import asyncio
from app.services.scene_service import get_scene_config


async def test():
    scene_key = "wang_explain"  # 你数据库里已有的

    config = await get_scene_config(scene_key)

    print("===== 场景配置 =====")
    print(config)


if __name__ == "__main__":
    asyncio.run(test())