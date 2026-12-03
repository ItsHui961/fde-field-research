# Ollama 环境自检脚本：启动前先跑这个，确认服务与模型就绪
# 用法：python scripts/check_ollama.py

import json  # 解析 Ollama 响应
import sys  # 退出码
import os  # 把项目根加入 sys.path，使 app 包可导入

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 项目根加入模块搜索路径

import requests  # HTTP 调用

from app.config import load_config  # 读取配置

cfg = load_config()["ollama"]  # 取 ollama 配置段

try:  # Ollama 可能根本没启动
    r = requests.get(cfg["host"] + "/api/tags", timeout=5)  # 列出本地已下载模型
    r.raise_for_status()  # 非 2xx 抛错
    models = [m["name"] for m in r.json().get("models", [])]  # 模型名列表
    print("[OK] Ollama 服务在线:", cfg["host"])  # 服务正常
    print("[OK] 已下载模型:", ", ".join(models) or "（空）")  # 打印模型
    if any(m.startswith(cfg["model"].split(":")[0]) for m in models):  # 检查目标模型（忽略 tag）
        print("[OK] 目标模型", cfg["model"], "就绪")  # 模型就绪
    else:  # 模型未下载
        print("[WARN] 未找到", cfg["model"], "，请执行: ollama pull", cfg["model"])  # 提示拉取
        sys.exit(2)  # 退出码 2 = 模型缺失
except requests.ConnectionError:  # 服务不可达
    print("[FAIL] Ollama 未启动或地址不对，请先执行: ollama serve")  # 启动提示
    sys.exit(1)  # 退出码 1 = 服务缺失
