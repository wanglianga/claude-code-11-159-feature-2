# syntax=docker/dockerfile:1
# 印酷云 · 定制印刷业务平台 —— 一键镜像
# 多阶段：Node 构建 React+TS 前端 → Python 运行 FastAPI + SQLite，并由 FastAPI 托管前端产物。

############################## 前端构建 ##############################
FROM node:22-alpine AS frontend-build
WORKDIR /build/frontend

# 国内构建可使用 npmmirror；如构建环境可直连 npm 官方源，可删除下一行
RUN npm config set registry https://registry.npmmirror.com

COPY frontend/package.json frontend/package-lock.json* ./
# 使用 npm install 而非 ci，兼容本地验证时产生的 lock 差异
RUN npm install --no-audit --no-fund

COPY frontend/ ./
RUN npm run build

############################## 后端运行时 ##############################
FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PRINT_DATA_DIR=/data \
    PRINT_FRONTEND_DIST=/app/frontend/dist \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /app/backend

# 先装依赖以利用层缓存
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# 后端代码
COPY backend/ ./

# 前端构建产物（config 默认推断 /app/frontend/dist，这里显式指定）
COPY --from=frontend-build /build/frontend/dist /app/frontend/dist

# 受控附件与 SQLite 数据目录（Compose 挂载卷）
RUN mkdir -p /data/attachments
VOLUME ["/data"]

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status==200 else 1)"

# 启动时自动建表并写入演示账号与业务样例（幂等）
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
