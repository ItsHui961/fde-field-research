# 安全审查模块：数据红线的执行者 —— 所有建议在出接口前都要过这一关
# 为什么单独成模块：红线是硬约束（教育-018/021/024/033），不能散落在业务代码里靠自觉。

import re  # 正则：扫描模型输出里的危险表述

from .config import load_config  # 读取红线开关
from . import store  # 审计写入

# 模块级缓存红线开关（运行期不变）
_RED = load_config()["red_lines"]  # red_lines 段的字典

# 危险表述模式：模型若在建议里声称"已直接修改培养计划/替学生选课"，必须拦下
_DANGEROUS_PATTERNS = [
    r"已(经)?(直接|自动|单方面)?(地)?(修改|变更|调整)(了)?培养(方案|计划)",  # 声称已改培养计划/方案
    r"已(经)?(直接|自动)?(替|为|帮)学生?(完成)?(选课|退课|修改成绩)",       # 声称已替学生操作
    r"已(经)?(自动)?(执行|完成|写入)(了)?(该|此|本)?(变更|调整|修改|操作)",  # 声称已自动执行变更
]
_DANGEROUS_RE = [re.compile(p) for p in _DANGEROUS_PATTERNS]  # 预编译正则，加速多次审查


def review_advice(advice_text: str) -> dict:
    """审查模型产出的建议文本是否触碰数据红线。

    入参：advice_text —— Ollama 模型生成的建议文本。
    出参：dict，{"passed": bool, "flag": str}；passed=False 表示禁止对外展示，flag 是触发原因。
    失败行为：入参非字符串时按不通过处理（宁可误拦，不可漏放）。
    """
    if not isinstance(advice_text, str):  # 类型防御：非文本一律不放行
        return {"passed": False, "flag": "建议文本类型异常，安全审查不予通过"}  # 拦截
    for pattern in _DANGEROUS_RE:  # 逐条扫描危险表述
        if pattern.search(advice_text):  # 命中任一模式
            # 为什么这么卡：教育-021 —— 系统只能"冲突检查与方案建议"，绝不能声称已自动改变培养计划
            return {"passed": False, "flag": f"建议包含越权表述（命中模式：{pattern.pattern}），已拦截"}  # 拦截并说明原因
    return {"passed": True, "flag": ""}  # 全部通过


def check_confirm_allowed(advice: dict) -> None:
    """人工确认前的最后一道检查：建议必须处于待确认状态且审查通过。

    入参：advice —— 建议条目 dict（含 status/safety/never_applied_auto）。
    出参：无。
    失败行为：状态不对或审查未通过时抛 ValueError，由接口层转统一错误。
    """
    if not _RED.get("advice_needs_human", True):  # 开关理论上固定为 True；防御性检查
        raise ValueError("配置错误：人工确认开关被关闭，违反红线")  # 配置被改坏时立即报错
    if advice.get("status") != "待确认":  # 只有"待确认"状态的建议可以走人工确认
        # 为什么这么卡：教育-024 —— 建议必须暂停等人核对，错误结果不能覆盖原记录
        raise ValueError(f"该建议当前状态为「{advice.get('status')}」，只有「待确认」状态可人工签核")  # 拒绝确认
    if advice.get("safety", {}).get("passed") is not True:  # 安全审查未通过的建议永远不能确认
        raise ValueError("该建议未通过安全审查，禁止确认生效")  # 红线拦截


def audit_and_log(action: str, operator: str, biz_id: str, detail: dict) -> None:
    """把一次关键动作写入审计日志（教育-033：每条建议留痕）。

    入参：action —— 动作名（如 advice_create/advice_confirm/veto）；
          operator —— 操作人姓名；biz_id —— 业务编号；detail —— 附加信息 dict。
    出参：无。
    失败行为：审计写入失败会抛异常，调用方必须让业务请求一并失败（不允许无审计的操作存在）。
    """
    entry = {  # 组装审计条目，字段对齐教育-033 的要求
        "biz_id": biz_id,          # 业务编号：串起一单的完整链路
        "action": action,          # 动作名
        "operator": operator,      # 签核人/操作人真实姓名
        "detail": detail,          # 资料版本、建议结果、人工改动等明细
    }
    store.append_audit(entry)  # 只追加写入
