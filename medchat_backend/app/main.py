# FastAPI 实例和路由注册
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.endpoints import router as chat_router
from app.core.database import engine
from app.models.record import Base
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker
from app.models.init_db import seed_initial_data

app = FastAPI(title="MedChat Sim API", version="1.0.0")

# 配置跨域（允许 UE5 发送请求）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(chat_router, prefix="/api")

@app.get("/")
async def root():
    return {"message": "Welcome to MedChat Simulation Backend. Engine is Running!"}

@app.on_event("startup")
async def startup():
    async with engine.begin() as conn:
        # 这行代码会自动根据你的 models 创建数据库表
        await conn.run_sync(Base.metadata.create_all)
    async_session = sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False
    )
    async with async_session() as db:
        await seed_initial_data(db)