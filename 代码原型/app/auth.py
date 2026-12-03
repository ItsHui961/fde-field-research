# 权限校验模块：四角色（教务主任/排课专员/教学质量专员/普通用户）的令牌认证与权限点校验
# 为什么这么卡：训练中心教育-014 —— 只有授权业务岗位可查看数据、禁止借用账号；
#               教育-009 —— 岗位不能越权签核。所以每个接口都必须先过这里。

from fastapi import Header  # 从请求头里取 X-User-Token

from . import resp  # 统一响应结构
from .config import load_config  # 读取 config.yaml 里的用户表与角色权限矩阵

# 模块级缓存：进程内只加载一次配置（配置在运行期不变）
_CONFIG = load_config()  # config.yaml 的完整字典

# 用户表：token -> 用户信息 dict，便于 O(1) 查询
_USER_MAP = {u["token"]: u for u in _CONFIG["users"]}  # 把列表转成哈希表

# 角色权限矩阵：角色名 -> 权限点集合
_ROLE_PERMS = {r: set(v["permissions"]) for r, v in _CONFIG["roles"].items()}  # set 加速成员判断


class AuthContext:
    """一次已认证请求的上下文：携带用户名、角色、权限集合。

    属性：name（用户名）、role（角色ID）、perms（权限点 set）。
    """

    def __init__(self, name: str, role: str, perms: set):
        """初始化认证上下文。

        入参：name —— 用户名；role —— 角色ID；perms —— 该角色的权限点集合。
        出参：无（构造对象）。
        失败行为：无（参数由 authenticate 保证合法）。
        """
        self.name = name    # 记录用户名，审计日志要用真实姓名
        self.role = role    # 记录角色ID，权限判断用
        self.perms = perms  # 记录权限集合，require() 里做成员判断


def authenticate(x_user_token: str = Header(default="")) -> AuthContext:
    """FastAPI 依赖：校验请求头 X-User-Token，返回认证上下文。

    入参：x_user_token —— 请求头 X-User-Token 的值（FastAPI 自动注入）。
    出参：AuthContext，认证通过的用户上下文。
    失败行为：令牌缺失或不合法时抛 HTTPException(401)，响应体为统一错误结构。
    """
    if not x_user_token:  # 没带令牌直接拒绝 —— 不允许匿名访问任何业务接口
        raise _denied(401, "NO_TOKEN", "缺少认证令牌，请在请求头携带 X-User-Token")  # 401 未认证
    user = _USER_MAP.get(x_user_token)  # 查用户表
    if user is None:  # 令牌不在用户表里 = 非法令牌
        # 为什么这么卡：教育-014 禁止借用他人账号，令牌必须一一对应到人
        raise _denied(401, "INVALID_TOKEN", "令牌无效或已被吊销")  # 401 令牌非法
    perms = _ROLE_PERMS.get(user["role"], set())  # 取该角色的权限点集合
    return AuthContext(name=user["name"], role=user["role"], perms=perms)  # 构造上下文


def require(ctx: AuthContext, perm: str) -> None:
    """校验用户是否持有指定权限点，没有则直接抛 403。

    入参：ctx —— authenticate 产出的认证上下文；perm —— 权限点字符串，如 "advice:confirm"。
    出参：无；通过时静默返回。
    失败行为：无权限时抛 HTTPException(403)，响应体为统一错误结构。
    """
    if perm not in ctx.perms:  # 权限点不在角色矩阵里 = 越权
        # 为什么这么卡：教育-009 岗位边界 —— 排课专员不能替教学质量专员签核，反之亦然
        raise _denied(403, "PERMISSION_DENIED", f"角色 {ctx.role} 无权限执行 {perm}")  # 403 越权


def _denied(status: int, code: str, msg: str):
    """构造携带统一错误结构的 HTTPException。

    入参：status —— HTTP 状态码；code —— 业务错误码；msg —— 中文错误描述。
    出参：HTTPException 实例，detail 为统一响应结构。
    失败行为：无（本函数就是失败路径本身）。
    """
    from fastapi import HTTPException  # 局部导入避免循环依赖
    return HTTPException(status_code=status, detail=resp.err(code, msg))  # detail 必须是统一结构
