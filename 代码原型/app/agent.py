# 智能体核心模块：调用 Ollama 本地模型，把"冷冰冰的冲突条目"翻译成"人能执行的建议"
# 分层原则：冲突判定归规则层（detector），模型只做解释与建议（教育-028：歧义不进自动推荐）。

import requests  # 通过 HTTP 调 Ollama，避免引入额外 SDK 依赖

# 独立 Session 并禁用系统代理：Ollama 是本机服务，走代理会被劫持（实测 502 Bad Gateway）
_SESSION = requests.Session()  # 复用连接，降低每次推理的握手开销
_SESSION.trust_env = False  # 不读系统代理环境变量 —— 本机服务必须直连

from .config import load_config, resolve_path  # 配置读取
from . import detector, store  # 冲突检测与数据读取
from . import safety  # 安全审查

# 模块级缓存模型配置
_CFG = load_config()  # 全量配置
_OLLAMA = _CFG["ollama"]  # ollama 段

# 系统提示词：把数据红线直接写进模型人格，双保险（代码审查 + 提示词约束）
_SYSTEM_PROMPT = (
    "你是知行职业学院的排课冲突咨询助手。你的职责是：根据给定的冲突事实，"
    "用不超过200字给出一份处理建议，包含：冲突原因解释、建议的处理步骤、需要人工核对的字段。"
    "硬性约束（违反即废弃）：1) 你只能给建议，绝不声称已自动修改培养计划、替学生选课或修改成绩；"
    "2) 每条建议必须注明『待人工确认』；3) 数据有歧义时明确说『需人工核对』，不要编造。"
)


def _call_ollama(prompt: str) -> str:
    """调用 Ollama /api/chat 接口生成文本。

    入参：prompt —— 拼装好的用户提示词。
    出参：字符串，模型回复文本。
    失败行为：连接失败/超时抛 requests.RequestException，由上层转"AI 服务不可用"错误；
              Ollama 返回错误时按响应体里的 error 字段抛 RuntimeError。
    """
    payload = {  # Ollama chat 接口的标准请求体
        "model": _OLLAMA["model"],  # 模型名从配置读取，不写死
        "messages": [  # 消息列表：系统约束 + 用户问题
            {"role": "system", "content": _SYSTEM_PROMPT},  # 系统提示：红线约束
            {"role": "user", "content": prompt},            # 用户提示：冲突事实
        ],
        "stream": False,  # 关闭流式：接口需要一次性拿到完整建议再做安全审查
        "options": {"temperature": _OLLAMA["temperature"]},  # 低温度保证建议稳定
    }
    r = _SESSION.post(  # 走禁用代理的会话直连本机 Ollama
        _OLLAMA["host"] + "/api/chat",  # 地址从配置读取
        json=payload,  # JSON 请求体
        timeout=_OLLAMA["timeout"],  # 超时从配置读取（7B 模型 CPU 推理慢）
    )
    r.raise_for_status()  # 非 2xx 抛 HTTPError
    body = r.json()  # 解析响应
    if "error" in body:  # Ollama 层错误（如模型未下载）
        raise RuntimeError("Ollama 返回错误：" + body["error"])  # 转成显式异常
    return body["message"]["content"]  # 返回回复文本


def create_advice(student: str, operator: str) -> dict:
    """为一名学生的冲突生成 AI 建议条目（含安全审查与审计）。

    入参：student —— 学号/学生名；operator —— 发起人姓名（审计用）。
    出参：dict，建议条目：{advice_id, biz_id, student, conflicts, advice, safety, status}。
    失败行为：无冲突时返回 status="无冲突"；Ollama 不可用抛 RequestException；
              模型输出触碰红线时 passed=False 且 status 保持"待确认"（绝不自动生效）。
    """
    conflicts = detector.detect_conflicts(student)  # 规则层先出冲突事实
    biz_id = conflicts[0]["biz_id"] if conflicts else store.new_biz_id()  # 复用检测业务编号
    advice_id = "ADV-" + biz_id[4:]  # 建议编号与业务编号对齐
    if not conflicts:  # 没冲突就没有必要打扰模型
        entry = {"advice_id": advice_id, "biz_id": biz_id, "student": student, "conflicts": [], "advice": "该学生当前无选课冲突。", "safety": {"passed": True, "flag": ""}, "status": "无冲突"}  # 直接返回
        safety.audit_and_log("advice_create", operator, biz_id, {"student": student, "result": "无冲突"})  # 照样留痕
        return entry  # 返回
    fact_lines = [f"- [{c['type']}] {c['course_id']}：{c['detail']}" for c in conflicts]  # 冲突事实列表
    prompt = f"学生 {student} 的选课冲突如下：\n" + "\n".join(fact_lines) + "\n请给出处理建议。"  # 拼用户提示词
    advice_text = _call_ollama(prompt)  # 调本地模型生成建议
    review = safety.review_advice(advice_text)  # 安全审查（红线拦截）
    entry = {  # 组装建议条目
        "advice_id": advice_id,          # 建议编号
        "biz_id": biz_id,                # 业务编号
        "student": student,              # 涉事学生
        "conflicts": conflicts,          # 冲突事实（模型解释的对象）
        "advice": advice_text,           # 模型建议原文
        "safety": review,                # 审查结果（passed/flag）
        "status": "待确认",              # 为什么这么卡：教育-024 —— 建议必须暂停等人核对，永不自动生效
    }
    safety.audit_and_log("advice_create", operator, biz_id, {"student": student, "advice_id": advice_id, "safety_passed": review["passed"]})  # 审计留痕
    return entry  # 返回完整建议条目
