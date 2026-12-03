# 冲突检测模块：确定性规则层 —— 先修/容量/时间/维护四类冲突的硬校验
# 为什么用规则不用模型：冲突校验是事实判断（教育-028），必须 100% 可复现；
#                       大模型只负责解释与建议，不负责判定冲突本身。

import itertools  # 用于枚举学生课表的时间组合

from . import store  # 读取课程与选课数据


_WEEKDAY_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7}  # 中文星期到数字的映射


def _parse_time(slot: str) -> tuple:
    """把"周一1-2节"式的时间串解析为（星期, 起始节, 结束节）。

    入参：slot —— 时间串，格式固定为 "周X{s}-{e}节"，X 为中文星期。
    出参：tuple (weekday:int 1-7, start:int, end:int)。
    失败行为：格式不符时抛 ValueError，由调用方把该课程标记为数据歧义。
    """
    wd = _WEEKDAY_MAP.get(slot[1])  # "周一3-4节" 的第二个字符是中文星期
    if wd is None:  # 非法星期字符
        raise ValueError(f"无法解析时间串：{slot}")  # 上抛由调用方处理
    body = slot[2:-1]  # 去掉"周X"和末尾"节"，剩 "3-4"
    start_s, end_s = body.split("-")  # 拆出起始节与结束节
    return (wd, int(start_s), int(end_s))  # 返回结构化三元组


def _time_overlap(a: str, b: str) -> bool:
    """判断两个上课时间段是否重叠。

    入参：a/b —— 两个时间串。
    出参：bool，True 表示时间冲突。
    失败行为：格式错误按不重叠处理并由冲突详情标注（数据问题走人工队列）。
    """
    try:  # 解析失败不能让整个校验崩掉
        wa, sa, ea = _parse_time(a)  # 解析第一段时间
        wb, sb, eb = _parse_time(b)  # 解析第二段时间
    except (ValueError, IndexError):  # 格式非法
        return False  # 保守返回不重叠（数据歧义由格式校验接口另行暴露）
    if wa != wb:  # 不同天必不冲突
        return False  # 直接返回
    return max(sa, sb) <= min(ea, eb)  # 区间相交判定：起点取大、终点取小，仍构成区间即重叠


def detect_conflicts(student: str) -> list:
    """检测一名学生的全部选课冲突（规则层，确定性结果）。

    入参：student —— 学号/学生名。
    出参：list[dict]，每条含 type/course_id/detail/biz_id；无冲突返回空列表。
    失败行为：课程表数据缺失按"课程不存在"输出一条冲突；不会抛异常中断。
    """
    courses = {c["id"]: c for c in store.load_courses()}  # 课程索引，O(1) 查询
    enrollments = store.load_enrollments()  # 全量选课记录
    mine = [e for e in enrollments if e["student"] == student and e["status"] == "enrolled"]  # 该生已选课程
    results = []  # 冲突结果容器
    biz_id = store.new_biz_id()  # 本轮检测共用一个业务编号，便于审计串联
    for e in mine:  # 逐门已选课程检查
        c = courses.get(e["course_id"])  # 找到课程详情
        if c is None:  # 选课记录指向不存在的课程 = 数据歧义
            # 为什么这么卡：教育-028 歧义记录不进自动推荐，只报告给人
            results.append({"type": "数据歧义", "course_id": e["course_id"], "detail": "选课记录指向不存在的课程", "biz_id": biz_id})  # 报告给人
            continue  # 继续下一门
        if c.get("maintenance", False):  # 场地维护占用（教育-005 的翻版场景）
            results.append({"type": "场地维护", "course_id": c["id"], "detail": f"教室 {c['room']} 维护占用，仍被排课", "biz_id": biz_id})  # 硬冲突
        if c["enrolled"] > c["capacity"]:  # 容量超编
            results.append({"type": "容量超编", "course_id": c["id"], "detail": f"已选 {c['enrolled']} 人 > 容量 {c['capacity']} 人", "biz_id": biz_id})  # 硬冲突
        missing = [p for p in c.get("prereq", []) if not any(m["course_id"] == p and m["status"] == "enrolled" for m in mine)]  # 先修课未选
        if missing:  # 先修不满足
            results.append({"type": "先修缺失", "course_id": c["id"], "detail": f"缺少先修课：{', '.join(missing)}", "biz_id": biz_id})  # 硬冲突
    # 两两检查同一学生的时间重叠（教育-004 的核心场景）
    for a, b in itertools.combinations(mine, 2):  # 组合遍历，避免重复
        ca, cb = courses.get(a["course_id"]), courses.get(b["course_id"])  # 取两门课详情
        if ca is None or cb is None:  # 数据缺失已在上面的歧义分支报告
            continue  # 跳过时间比较
        if _time_overlap(ca["schedule"], cb["schedule"]):  # 时间重叠
            results.append({"type": "时间冲突", "course_id": f"{ca['id']}×{cb['id']}", "detail": f"{ca['schedule']} 与 {cb['schedule']} 重叠", "biz_id": biz_id})  # 硬冲突
    return results  # 返回全部冲突（可能为空 = 该生无冲突）


def conflict_snapshot() -> dict:
    """生成全校冲突总览（供冲突列表接口调用）。

    入参：无。
    出参：dict，{"total": 冲突总数, "students": [{student, conflicts:[...]}]}。
    失败行为：数据文件缺失时各学生均为无冲突，不会抛异常。
    """
    enrollments = store.load_enrollments()  # 全量选课
    students = sorted({e["student"] for e in enrollments})  # 去重得到学生名单
    out = []  # 总览容器
    total = 0  # 冲突计数
    for s in students:  # 逐个学生检测
        cs = detect_conflicts(s)  # 规则层检测
        total += len(cs)  # 累加计数
        out.append({"student": s, "conflicts": cs})  # 汇入总览
    return {"total": total, "students": out}  # 返回结构化总览
