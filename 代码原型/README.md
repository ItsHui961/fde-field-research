# 排课冲突咨询智能体（course-conflict-agent）

> 场景：知行职业学院「排课选课与教务协作」训练中心的落地演练
> 技术栈（锁定，不替换）：Python 3.10+ · FastAPI · Ollama（qwen2.5:7b） · config.yaml 集中配置

## 数据红线（硬约束，代码里物理执行）

| 红线 | 依据 | 实现位置 |
| --- | --- | --- |
| 不自动改变培养计划 | 教育-018/021 | `store.save_courses()` 直接抛 `PermissionError`，连写入入口都没有 |
| 建议必须人工确认后生效 | 教育-024 | 建议状态机 `待确认 → 已确认（人工签核）`，永不自动应用 |
| 课程数据只读 | 教育-012 | `/api/courses` 只有 GET |
| 错误建议不覆盖原记录 | 教育-024 | 安全审查未通过的建议禁止确认 |
| 全程审计留痕 | 教育-033 | 生成/签核/否决全部追加写入 `audit_log.json` |

## 角色与权限

| 角色 | 令牌（演示） | 权限 |
| --- | --- | --- |
| 教务主任（顾明岚） | `token-guwulan-admin` | 全部：冲突读、建议生成/签核、审计、课程读 |
| 排课专员（唐映秋） | `token-tangyingqiu-scheduler` | 冲突读、建议生成/签核、课程读 |
| 教学质量专员（傅景） | `token-fujing-quality` | 冲突读、**否决**、审计、课程读 |
| 普通用户（辅导员等） | `token-viewer-001` | 只读：冲突、课程 |

## 快速开始

```bash
# 1) 安装依赖
pip install -r requirements.txt

# 2) 启动 Ollama 并拉取模型（已就绪可跳过）
ollama serve
ollama pull qwen2.5:7b

# 3) 自检 Ollama 环境
python scripts/check_ollama.py

# 4) 启动服务
uvicorn app.main:app --host 127.0.0.1 --port 8000

# 5) 另开终端跑验证脚本（Ollama 离线时 AI 用例自动跳过）
python scripts/verify.py
```

## 接口一览

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | /api/health | 无 | 探活 |
| GET | /api/courses | course:read | 课程表（只读） |
| GET | /api/conflicts | conflict:read | 全校冲突总览 |
| GET | /api/conflicts/{student} | conflict:read | 单学生冲突（先修/容量/时间/维护四类） |
| POST | /api/advice | advice:create | 生成 AI 处理建议（Ollama） |
| POST | /api/advice/{id}/confirm | advice:confirm | 人工签核 |
| POST | /api/advice/{id}/veto | advice:veto | 质量专员否决 |
| GET | /api/audit | audit:read | 审计日志 |

所有接口统一返回：`{"ok": bool, "data": ..., "error": {"code": str, "msg": str}}`
