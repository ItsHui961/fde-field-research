# 数据存储模块：JSON 文件库 + 线程锁，试点期替代数据库
# 设计要点：课程表是只读红线（教育-012），本模块从物理上禁止写入 courses.json；
#           审计日志只追加（教育-033），不提供修改与删除入口。

import json  # JSON 读写
import os  # 路径与文件存在性判断
import threading  # 线程锁：FastAPI 多线程并发下保护 JSON 文件
import uuid  # 生成业务编号（BUS-xxxx）与建议编号（ADV-xxxx）

from .config import resolve_path  # 把配置里的相对路径解析为绝对路径

# 两把锁分开：选课记录与审计日志写入互不阻塞
_ENROLL_LOCK = threading.Lock()  # 保护 enrollments.json 的并发写
_AUDIT_LOCK = threading.Lock()   # 保护 audit_log.json 的并发追加


def _read_json(path: str, default):
    """读取一个 JSON 文件，文件不存在时返回默认值。

    入参：path —— 绝对路径；default —— 文件缺失时返回的默认值（通常是 [] 或 {}）。
    出参：JSON 反序列化后的 Python 对象。
    失败行为：文件损坏（JSON 语法错）时抛 json.JSONDecodeError，由调用方决定是否兜底 —— 数据损坏必须显性暴露，不能悄悄清空。
    """
    if not os.path.exists(path):  # 首次启动可能还没有数据文件
        return default  # 返回调用方给定的默认值
    with open(path, "r", encoding="utf-8") as f:  # UTF-8 读，防中文乱码
        return json.load(f)  # 解析并返回


def _write_json(path: str, data) -> None:
    """把对象写入 JSON 文件（先写临时文件再原子替换，防止写一半崩溃留下脏文件）。

    入参：path —— 绝对路径；data —— 可序列化对象。
    出参：无。
    失败行为：磁盘错误时抛异常向上传播；临时文件残留不影响原数据。
    """
    tmp = path + ".tmp"  # 临时文件路径
    with open(tmp, "w", encoding="utf-8") as f:  # 先写临时文件
        json.dump(data, f, ensure_ascii=False, indent=2)  # ensure_ascii=False 保留中文可读性
    os.replace(tmp, path)  # 原子替换：Windows/Linux 上都是原子操作，避免半截写入


# ---------------- 课程表（只读红线区） ----------------

def load_courses() -> list:
    """读取课程表（培养方案侧数据）。

    入参：无。
    出参：list[dict]，每门课含 id/name/teacher/capacity/enrolled/schedule/room/prereq/maintenance。
    失败行为：文件缺失返回空列表；文件损坏抛 JSONDecodeError。
    """
    return _read_json(resolve_path_from_cfg("courses"), [])  # 课程表按配置路径读取


def save_courses(*_args, **_kwargs):
    """禁止保存课程表 —— 这是数据红线的物理实现。

    入参：任意（故意吞掉所有参数）。
    出参：无。
    失败行为：任何调用都会抛 PermissionError。
    """
    # 为什么这么卡：教育-012「可读课程和冲突，不能自动替学生选课或修改成绩」；
    # 教育-018/021「不自动改变培养计划」。培养计划只能由人在教务系统里改，程序里连入口都不给。
    raise PermissionError("红线：课程表与培养计划为只读，系统不提供任何写入入口")


# ---------------- 选课记录（人工确认后可写） ----------------

def load_enrollments() -> list:
    """读取学生选课记录。

    入参：无。
    出参：list[dict]，每条含 student/course_id/status（enrolled=已选 / pending_change=待确认变更）。
    失败行为：同 _read_json。
    """
    return _read_json(resolve_path_from_cfg("enrollments"), [])  # 选课记录按配置路径读取


def save_enrollments(rows: list) -> None:
    """写入学生选课记录（带锁）。

    入参：rows —— 完整的选课记录列表（全量覆盖写，数据量小适用）。
    出参：无。
    失败行为：磁盘错误抛异常；并发时由锁串行化。
    """
    with _ENROLL_LOCK:  # 加锁防止多请求同时写坏文件
        _write_json(resolve_path_from_cfg("enrollments"), rows)  # 原子写回


def new_biz_id() -> str:
    """生成一个业务编号（BUS- 前缀 + 8 位短随机码）。

    入参：无。
    出参：字符串业务编号，如 "BUS-3f9a2c1d"。
    失败行为：uuid4 碰撞概率可忽略，不处理。
    """
    return "BUS-" + uuid.uuid4().hex[:8]  # 截取 8 位十六进制，够试点期用


# ---------------- 审计日志（只追加区） ----------------

def append_audit(entry: dict) -> None:
    """追加一条审计记录（只增不改不删）。

    入参：entry —— 审计条目 dict，至少含 biz_id/action/operator/detail。
    出参：无。
    失败行为：磁盘错误抛异常 —— 审计写不进去时业务必须失败，不能静默丢日志。
    """
    with _AUDIT_LOCK:  # 加锁串行追加
        rows = _read_json(resolve_path_from_cfg("audit_log"), [])  # 先读现有日志
        rows.append(entry)  # 追加新条目
        _write_json(resolve_path_from_cfg("audit_log"), rows)  # 整体写回（量大后应换数据库）


def load_audit() -> list:
    """读取全部审计日志。

    入参：无。
    出参：list[dict]，按时间先后排列。
    失败行为：同 _read_json。
    """
    return _read_json(resolve_path_from_cfg("audit_log"), [])  # 审计日志按配置路径读取


def resolve_path_from_cfg(key: str) -> str:
    """按配置键名（courses/enrollments/audit_log）解析出数据文件绝对路径。

    入参：key —— config.yaml data_paths 段下的键名。
    出参：字符串绝对路径。
    失败行为：键不存在时抛 KeyError（配置错误，早暴露）。
    """
    from .config import load_config  # 局部导入，避免模块加载顺序问题
    cfg = load_config()  # 每次读取最新配置（文件库试点期开销可接受）
    return resolve_path(cfg["data_paths"][key])  # 交给统一路径解析函数
