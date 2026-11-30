# 运行镜像：核心功能只用标准库；Tablestore 镜像（给 lifeboard 读历史）需要额外依赖
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src \
    BANK_NOTIFY_STATE=/data/state.json

WORKDIR /app

# tablestore：把每笔变动抄一份到 Tablestore 的 bank_tx 表，供 lifeboard 查历史
RUN pip install --no-cache-dir "tablestore>=6.4" \
 && rm -rf /root/.cache/pip

# 只拷代码，不拷 .git / 文档 / 测试
COPY src/ ./src/
COPY pyproject.toml README.md ./

# 非 root 运行；状态文件落 /data，建议挂卷持久化
RUN useradd -m -u 10001 app \
 && mkdir -p /data \
 && chown -R app:app /app /data

USER app

# 所有敏感信息都靠环境变量注入，镜像里不含任何账号/密钥
ENTRYPOINT ["python", "-m", "bank_notify.cli"]
CMD ["listen"]