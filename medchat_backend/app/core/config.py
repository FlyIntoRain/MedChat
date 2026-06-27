from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    DATABASE_URL: str
    REDIS_URL: str
    LLM_API_KEY: str
    LLM_BASE_URL: str = "https://api.openai.com/v1"
    # 新增阿里云 API KEY
    DASHSCOPE_API_KEY: str

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"  # 忽略 .env 中多余的变量
    )

settings = Settings()