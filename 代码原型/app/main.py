# 服务入口模块：FastAPI 路由层 —— 只做「认证 → 权限 → 业务 → 统一响应」，不写业务逻辑
# 启动命令：uvicorn app.main:app --host 127.0.0.1 --port 8000

from typing import Optional  # 可选字段类型标注

import requests  # 用于捕获 Ollama 调用的网络类异常

from fastapi import FastAPI, Depends, HTTPException  # Web 框架核心
from fastapi.responses import JSONResponse  # 自定义错误响应体
from pydantic import BaseModel  # 请求体模型

from . import resp  # 统一响应结构
from .auth import authenticate, require, AuthContext  # 认证与权限
from . import detector  # 冲突规则层
from . import agent  # 智能体核心（Ollama）
from . import safety  # 安全审查与审计
from . import store  # 数据存储

app = FastAPI(title="排课冲突咨询智能体", version="0.1.0")  # FastAPI 应用实例


@app.exception_handler(HTTPException)
def http_exc_handler(request, exc: HTTPException):
    """把 HTTPException 的 detail（统一结构）原样作为响应体返回。

    入参：request —— 请求对象；exc —— 异常实例。
    出参：JSONResponse，body 为 {"ok":false,"data":null,"error":{...}}。
    失败行为：无（本函数就是失败路径的出口）。
    """
    return JSONResponse(status_code=exc.status_code, content=exc.detail)  # detail 已是统一结构


@app.exception_handler(Exception)
def generic_exc_handler(request, exc: Exception):
    """兜底异常处理：任何未捕获异常都转统一错误结构，不泄漏堆栈给调用方。

    入参：request —— 请求对象；exc —— 任意异常。
    出参：JSONResponse，body 为统一错误结构（500 INTERNAL_ERROR）。
    失败行为：无（本函数就是最后的安全网）。
    """
    return JSONResponse(status_code=500, content=resp.err("INTERNAL_ERROR", f"服务内部错误：{exc}"))  # 统一出口


# ---------------- 健康检查 ----------------

@app.get("/api/health")
def health():
    """健康检查接口（无需认证，供探活与验证脚本使用）。

    入参：无。
    出参：统一结构，data 含服务名与版本。
    失败行为：无。
    """
    return resp.ok({"service": "course-conflict-agent", "version": "0.1.0"})  # 固定探活信息


# ---------------- 课程表（只读） ----------------

@app.get("/api/courses")
def list_courses(ctx: AuthContext = Depends(authenticate)):
    """课程列表接口（只读红线区）。

    入参：ctx —— 认证上下文（请求头 X-User-Token 自动注入）。
    出参：统一结构，data 为课程数组。
    失败行为：无 course:read 权限时 403。
    """
    require(ctx, "course:read")  # 先验权限，再查数据
    return resp.ok(store.load_courses())  # 只读返回，无任何写入入口


# ---------------- 冲突查询 ----------------

@app.get("/api/conflicts")
def conflicts_overview(ctx: AuthContext = Depends(authenticate)):
    """全校冲突总览接口。

    入参：ctx —— 认证上下文。
    出参：统一结构，data = {"total": n, "students": [...]}。
    失败行为：无 conflict:read 权限时 403。
    """
    require(ctx, "conflict:read")  # 权限校验
    return resp.ok(detector.conflict_snapshot())  # 规则层确定性结果


@app.get("/api/conflicts/{student}")
def conflicts_of(student: str, ctx: AuthContext = Depends(authenticate)):
    """单学生冲突查询接口。

    入参：student —— 学号/学生名；ctx —— 认证上下文。
    出参：统一结构，data = {"student": ..., "conflicts": [...]}。
    失败行为：无 conflict:read 权限时 403。
    """
    require(ctx, "conflict:read")  # 权限校验
    return resp.ok({"student": student, "conflicts": detector.detect_conflicts(student)})  # 确定性检测


# ---------------- AI 建议 ----------------

class AdviceRequest(BaseModel):
    """生成建议的请求体模型。"""

    student: str  # 涉事学生学号/姓名


@app.post("/api/advice")
def create_advice(body: AdviceRequest, ctx: AuthContext = Depends(authenticate)):
    """生成 AI 处理建议接口（调用 Ollama）。

    入参：body —— {student}；ctx —— 认证上下文（需 advice:create 权限）。
    出参：统一结构，data 为建议条目（status 恒为「待确认」或「无冲突」）。
    失败行为：Ollama 不可用时返回 503 AI_UNAVAILABLE；越权返回 403。
    """
    require(ctx, "advice:create")  # 为什么这么卡：教育-009 —— 只有授权岗位可发起复核
    try:  # Ollama 调用可能因服务未启动/模型未下载失败
        entry = agent.create_advice(body.student, operator=ctx.name)  # 生成建议（内部含安全审查+审计）
    except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:  # 网络类失败（含代理劫持返回的 502）
        raise HTTPException(status_code=503, detail=resp.err("AI_UNAVAILABLE", f"Ollama 服务不可用：{e}"))  # 503 明确指向依赖
    except RuntimeError as e:  # Ollama 返回业务错误（如模型未 pull）
        raise HTTPException(status_code=503, detail=resp.err("AI_MODEL_ERROR", str(e)))  # 503 模型问题
    return resp.ok(entry)  # 正常返回建议条目


@app.post("/api/advice/{advice_id}/confirm")
def confirm_advice(advice_id: str, ctx: AuthContext = Depends(authenticate)):
    """人工确认（签核）建议接口。

    入参：advice_id —— 建议编号；ctx —— 认证上下文（需 advice:confirm 权限）。
    出参：统一结构，data = {"advice_id": ..., "status": "已确认（人工签核）", "operator": ...}。
    失败行为：找不到建议或状态不符时 400；无权限 403。
    """
    require(ctx, "advice:confirm")  # 为什么这么卡：教育-009 —— 岗位不能越权签核
    advice = _find_advice(advice_id)  # 从审计日志中找最近一次生成记录
    try:  # 确认前置检查可能拒绝
        safety.check_confirm_allowed(advice)  # 红线检查：待确认 + 审查通过
    except ValueError as e:  # 前置检查不通过
        raise HTTPException(status_code=400, detail=resp.err("CONFIRM_REJECTED", str(e)))  # 400 说明原因
    advice["status"] = "已确认（人工签核）"  # 仅更新状态文案，不写课程/培养计划数据
    safety.audit_and_log("advice_confirm", ctx.name, advice["biz_id"], {"advice_id": advice_id})  # 审计留痕（教育-033）
    return resp.ok({"advice_id": advice_id, "status": advice["status"], "operator": ctx.name})  # 返回签核结果


@app.post("/api/advice/{advice_id}/veto")
def veto_advice(advice_id: str, ctx: AuthContext = Depends(authenticate)):
    """教学质量专员否决建议接口。

    入参：advice_id —— 建议编号；ctx —— 认证上下文（需 advice:veto 权限）。
    出参：统一结构，data = {"advice_id": ..., "status": "已否决"}。
    失败行为：无 advice:veto 权限 403（排课专员/教务主任都否决不了）。
    """
    require(ctx, "advice:veto")  # 为什么这么卡：教育-020 —— 否决权只在教学质量专员手里
    advice = _find_advice(advice_id)  # 定位建议
    safety.audit_and_log("advice_veto", ctx.name, advice["biz_id"], {"advice_id": advice_id, "reason": "教学质量专员否决"})  # 留痕
    return resp.ok({"advice_id": advice_id, "status": "已否决"})  # 返回否决结果


# ---------------- 审计查询 ----------------

@app.get("/api/audit")
def audit_log(ctx: AuthContext = Depends(authenticate)):
    """审计日志查询接口。

    入参：ctx —— 认证上下文（需 audit:read 权限，只有教务主任与教学质量专员）。
    出参：统一结构，data 为审计条目数组。
    失败行为：无权限 403。
    """
    require(ctx, "audit:read")  # 为什么这么卡：教育-033 —— 审计查阅权限定岗
    return resp.ok(store.load_audit())  # 只读返回


# ---------------- 内部工具 ----------------

def _find_advice(advice_id: str) -> dict:
    """从审计日志里检索指定建议的最近一次生成记录。

    入参：advice_id —— 建议编号。
    出参：dict，建议条目（含 status/safety/biz_id）。
    失败行为：找不到时抛 HTTPException(404)。
    """
    for entry in reversed(store.load_audit()):  # 从最新往回找
        d = entry.get("detail", {})  # 审计明细
        if entry.get("action") == "advice_create" and d.get("advice_id") == advice_id:  # 命中生成记录
            return {  # 重建建议条目（审计即事实源）
                "advice_id": advice_id,  # 建议编号
                "biz_id": entry["biz_id"],  # 业务编号
                "student": d.get("student", ""),  # 涉事学生
                "safety": {"passed": d.get("safety_passed", False), "flag": ""},  # 审查结果
                "status": "待确认",  # 生成记录里未确认即待确认（确认动作会另写审计，但状态判定以此为准）
            }
    raise HTTPException(status_code=404, detail=resp.err("ADVICE_NOT_FOUND", f"未找到建议 {advice_id}"))  # 404 未找到
