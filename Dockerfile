# syntax=docker/dockerfile:1
# 建设企业合同条款协商平台 —— 单镜像多阶段构建（React/TS 构建 + FastAPI 运行）

# ---------- 阶段 1：构建前端 ----------
FROM node:22-alpine AS web
WORKDIR /web
RUN npm config set registry https://registry.npmmirror.com
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund --cache /tmp/npmcache
COPY frontend/ ./
RUN npm run build

# ---------- 阶段 2：后端运行时 ----------
FROM python:3.12-slim AS api
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    PLATFORM_DB=/app/data/platform.db
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt
COPY backend/ /app/backend/
# 前端构建产物由 FastAPI 直接托管（PROJECT_ROOT/frontend/dist）
COPY --from=web /web/dist /app/frontend/dist
RUN mkdir -p /app/data
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=25s --retries=6 \
  CMD python -c "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=5); sys.exit(0 if r.status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000"]
