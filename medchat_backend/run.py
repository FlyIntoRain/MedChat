# 项目启动脚本
import uvicorn

if __name__ == "__main__":
    # reload=True 表示当你修改代码后，服务器会自动重启，极大提升开发效率
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)