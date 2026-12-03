# 统一响应结构模块：全系统对外接口的唯一出口格式
# 约定（来自用户代码规范）：{"ok": bool, "data": ..., "error": {"code": str, "msg": str}}


def ok(data=None):
    """构造成功响应。

    入参：data —— 任意可 JSON 序列化的业务数据，默认 None。
    出参：dict，形如 {"ok": True, "data": data, "error": None}。
    失败行为：data 不可序列化时由 FastAPI 在序列化阶段报错，本函数不做兜底（尽早暴露问题）。
    """
    return {"ok": True, "data": data, "error": None}  # 成功时 error 恒为 None，方便调用方判空


def err(code: str, msg: str):
    """构造失败响应。

    入参：code —— 错误码字符串（大写下划线风格，如 "PERMISSION_DENIED"）；
          msg —— 面向人的中文错误描述。
    出参：dict，形如 {"ok": False, "data": None, "error": {"code": code, "msg": msg}}。
    失败行为：code/msg 非字符串时会污染响应结构，这里强制转 str 兜底。
    """
    # 强制转 str，防止调用方误传对象导致统一结构被破坏
    return {"ok": False, "data": None, "error": {"code": str(code), "msg": str(msg)}}
