import redis.asyncio as redis
from app.core.config import settings

# 创建异步 Redis 连接池
redis_pool = redis.from_url(settings.REDIS_URL, encoding="utf-8", decode_responses=True)

async def get_redis():
    return redis_pool