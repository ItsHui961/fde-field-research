# 配置解析模块：config.yaml 的唯一读取入口，其他模块一律从这里拿配置
import os  # 用于拼接当前文件所在目录，保证相对路径以项目根为基准

import yaml  # PyYAML：解析 config.yaml


def _project_root() -> str:
    """返回项目根目录的绝对路径。

    入参：无。
    出参：字符串，项目根目录（config.yaml 所在目录）。
    失败行为：本项目结构固定，不会失败；若目录被移动则返回错误路径，由 load_config 报错暴露。
    """
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # app/config.py 的上一级即项目根


def load_config() -> dict:
    """加载并返回全局配置字典。

    入参：无（内部固定读取项目根下的 config.yaml）。
    出参：dict，与 config.yaml 结构一致的配置字典。
    失败行为：文件缺失或 YAML 语法错误时抛出 FileNotFoundError / yaml.YAMLError，服务应拒绝启动（配置错误必须早暴露）。
    """
    cfg_path = os.path.join(_project_root(), "config.yaml")  # 拼出配置文件绝对路径
    with open(cfg_path, "r", encoding="utf-8") as f:  # 显式 UTF-8，避免 Windows 默认 GBK 读取中文乱码
        return yaml.safe_load(f)  # safe_load 只解析普通结构，拒绝执行任意对象（安全）


def resolve_path(rel_path: str) -> str:
    """把配置里的相对路径解析为以项目根为基准的绝对路径。

    入参：rel_path —— 配置文件中的相对路径字符串，如 "data/courses.json"。
    出参：字符串，绝对路径。
    失败行为：入参为空时抛 ValueError；路径不存在由调用方自行处理。
    """
    if not rel_path:  # 防御空字符串，避免 os.path.join 产生意外路径
        raise ValueError("配置路径不能为空")  # 空路径属于配置错误，直接抛出
    return os.path.join(_project_root(), rel_path)  # 相对路径一律相对项目根，不受启动目录影响
