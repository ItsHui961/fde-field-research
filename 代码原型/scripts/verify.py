# 端到端验证脚本：不依赖 Ollama 也能跑通核心链路（AI 建议步骤自动跳过）
# 用法：先启动服务（uvicorn app.main:app --port 8000），再执行 python scripts/verify.py

import os  # 路径处理
import sys  # 退出码与模块路径

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 项目根加入模块搜索路径

import requests  # HTTP 客户端

BASE = "http://127.0.0.1:8000"  # 服务地址（与 config.yaml server 段保持一致）
ADMIN = {"X-User-Token": "token-guwulan-admin"}          # 教务主任
SCHED = {"X-User-Token": "token-tangyingqiu-scheduler"}  # 排课专员
QUAL = {"X-User-Token": "token-fujing-quality"}          # 教学质量专员
VIEW = {"X-User-Token": "token-viewer-001"}              # 普通用户

passed, failed = 0, 0  # 通过/失败计数器


def check(name: str, cond: bool):
    """打印一条用例结果并计数。

    入参：name —— 用例名；cond —— 布尔断言结果。
    出参：无。
    失败行为：断言失败只计数不中断，最后统一汇总。
    """
    global passed, failed  # 引用全局计数
    print(("  [PASS] " if cond else "  [FAIL] ") + name)  # 打印结果
    passed, failed = passed + (1 if cond else 0), failed + (0 if cond else 1)  # 累加


print("== 1. 健康检查 ==")  # 分组标题
r = requests.get(BASE + "/api/health", timeout=10).json()  # 探活
check("health.ok=True", r["ok"] is True)  # 断言统一结构

print("== 2. 认证与权限 ==")  # 分组标题
r = requests.get(BASE + "/api/courses", timeout=10)  # 不带令牌
check("无令牌返回 401 统一结构", r.status_code == 401 and r.json()["ok"] is False)  # 匿名拒绝
r = requests.get(BASE + "/api/courses", headers={"X-User-Token": "bad-token"}, timeout=10)  # 假令牌
check("假令牌返回 401", r.status_code == 401)  # 非法令牌拒绝
r = requests.get(BASE + "/api/courses", headers=VIEW, timeout=10).json()  # 普通用户查课程
check("普通用户可读课程", r["ok"] and len(r["data"]) == 4)  # 只读权限生效
r = requests.get(BASE + "/api/audit", headers=VIEW, timeout=10)  # 普通用户查审计
check("普通用户查审计被拒 403", r.status_code == 403 and r.json()["error"]["code"] == "PERMISSION_DENIED")  # 越权拦截

print("== 3. 冲突检测（规则层，不依赖模型） ==")  # 分组标题
r = requests.get(BASE + "/api/conflicts/张同学", headers=SCHED, timeout=10).json()  # 张同学的冲突
types = {c["type"] for c in r["data"]["conflicts"]}  # 冲突类型集合
check("张同学命中 时间冲突", "时间冲突" in types)  # CS201×CS301 周一 2-3节 vs 3-4节
check("张同学命中 先修缺失", "先修缺失" in types)  # CS201 需要 CS101
check("张同学命中 场地维护", "场地维护" in types)  # EE110 实训室3 维护中

print("== 4. AI 建议（Ollama 在线才执行，离线自动跳过） ==")  # 分组标题
r = requests.post(BASE + "/api/advice", headers=SCHED, json={"student": "张同学"}, timeout=180)  # 生成建议
if r.status_code == 503:  # Ollama 未启动
    print("  [SKIP] Ollama 离线，AI 建议用例跳过（这不影响规则层验收）")  # 跳过说明
else:  # Ollama 在线
    data = r.json()["data"]  # 建议条目
    check("建议状态=待确认（红线：永不自动生效）", data["status"] == "待确认")  # 红线2
    advice_id = data["advice_id"]  # 取建议编号供后续用例
    r2 = requests.post(BASE + f"/api/advice/{advice_id}/confirm", headers=VIEW, timeout=10)  # 普通用户试图签核
    check("普通用户签核被拒 403", r2.status_code == 403)  # 权限矩阵
    r3 = requests.post(BASE + f"/api/advice/{advice_id}/veto", headers=SCHED, timeout=10)  # 排课专员试图否决
    check("排课专员否决被拒 403（否决权只在质量专员）", r3.status_code == 403)  # 教育-020
    r4 = requests.post(BASE + f"/api/advice/{advice_id}/confirm", headers=SCHED, timeout=10)  # 排课专员签核
    check("排课专员签核成功", r4.status_code == 200 and r4.json()["data"]["status"] == "已确认（人工签核）")  # 正常签核
    r5 = requests.post(BASE + f"/api/advice/{advice_id}/confirm", headers=SCHED, timeout=10)  # 重复签核
    check("重复签核被拒 400（状态已变）", r5.status_code == 400)  # 状态机
    r6 = requests.get(BASE + "/api/audit", headers=QUAL, timeout=10).json()  # 质量专员查审计
    actions = {e["action"] for e in r6["data"]}  # 动作集合
    check("审计包含 advice_create 与 advice_confirm", {"advice_create", "advice_confirm"} <= actions)  # 教育-033

print(f"\n结果：{passed} 通过 / {failed} 失败")  # 汇总
sys.exit(0 if failed == 0 else 1)  # 退出码：0 全过 / 1 有失败
