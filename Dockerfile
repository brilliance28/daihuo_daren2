# 智选工作台（美妆带货智能体 v2.1）— 云端私有化部署镜像
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    HOST=0.0.0.0 \
    PORT=8765 \
    WB_DATA_DIR=/app/data \
    CHANMAMA_ORDER_PROFILE=on \
    CHANMAMA_CHANNEL_METRICS=on \
    CHANMAMA_COMMERCE_AUTHORS=on

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app /app/app
COPY docs /app/docs
COPY run.py /app/run.py
COPY README.md /app/README.md

RUN mkdir -p /app/data

EXPOSE 8765

# 必须固定 --workers 1：内存态任务表 TASKS 与蝉妈妈同查询单飞锁依赖单进程协调
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8765", "--workers", "1"]
