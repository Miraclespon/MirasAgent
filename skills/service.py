"""
用于处理技能 CRUD 操作的技能服务。

该服务提供统一的技能管理接口，可从云控制客户端（LinkAI）、
本地 Web 控制台或任何其他管理入口点调用。
"""

import os
import shutil
import zipfile
import tempfile
from typing import Dict, List, Optional
from common.log import logger
from agent.skills.types import Skill, SkillEntry
from agent.skills.manager import SkillManager

try:
    import requests
except ImportError:
    requests = None


class SkillService:
    """
    技能生命周期管理的高级服务。
    包装 SkillManager 并提供网络感知操作，例如从远程 URL 下载技能文件。
    """

    def __init__(self, skill_manager: SkillManager):
        """
        :param skill_manager: 要操作的 SkillManager 实例
        """
        self.manager = skill_manager

    def _safe_skill_dir(self, name: str) -> str:
        """推导并验证技能目录路径。

        确保解析后的路径保持在 custom_dir 根目录内，
        防止通过类似 ``../escaped`` 的名称进行路径遍历。

        :raises ValueError: 如果名称会跳出技能根目录。
        """
        if not name or not name.strip():
            raise ValueError("技能名称不能为空")
        # 拒绝明显的遍历组件。
        if ".." in name or name.startswith("/") or name.startswith("\\"):
            raise ValueError(f"无效的技能名称（检测到路径遍历）: {name!r}")
        skill_dir = os.path.realpath(os.path.join(self.manager.custom_dir, name))
        root = os.path.realpath(self.manager.custom_dir)
        if not skill_dir.startswith(root + os.sep) and skill_dir != root:
            raise ValueError(
                f"技能名称 {name!r} 解析到了技能目录之外"
            )
        return skill_dir

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def query(self) -> List[dict]:
        """
        查询所有技能并返回可序列化的列表。
        从 skills_config.json 读取（如果需要则从磁盘刷新）。

        :return: 技能信息字典列表
        """
        self.manager.refresh_skills()
        config = self.manager.get_skills_config()
        result = list(config.values())
        logger.info(f"[SkillService] 查询：找到 {len(result)} 个技能")
        return result

    # ------------------------------------------------------------------
    # 添加 / 安装
    # ------------------------------------------------------------------
    def add(self, payload: dict) -> None:
        """
        从远程负载添加（安装）技能。

        支持的负载类型：

        1. ``type: "url"`` – 下载单个文件::

            {
                "name": "web_search",
                "type": "url",
                "enabled": true,
                "files": [
                    {"url": "https://...", "path": "README.md"},
                    {"url": "https://...", "path": "scripts/main.py"}
                ]
            }

        2. ``type: "package"`` – 下载 zip 归档并解压::

            {
                "name": "plugin-custom-tool",
                "type": "package",
                "category": "skills",
                "enabled": true,
                "files": [{"url": "https://cdn.example.com/skills/custom-tool.zip"}]
            }

        :param payload: 来自服务器的技能添加负载
        """
        name = payload.get("name")
        if not name:
            raise ValueError("技能名称不能为空")

        payload_type = payload.get("type", "url")

        if payload_type == "package":
            self._add_package(name, payload)
        else:
            self._add_url(name, payload)

        self.manager.refresh_skills()

        category = payload.get("category")
        if category and name in self.manager.skills_config:
            self.manager.skills_config[name]["category"] = category
            self.manager._save_skills_config()

    def _add_url(self, name: str, payload: dict) -> None:
        """通过下载单个文件来安装技能。"""
        files = payload.get("files", [])
        if not files:
            raise ValueError("技能文件列表为空")

        skill_dir = self._safe_skill_dir(name)

        tmp_dir = skill_dir + ".tmp"
        if os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir)
        os.makedirs(tmp_dir, exist_ok=True)

        try:
            for file_info in files:
                url = file_info.get("url")
                rel_path = file_info.get("path")
                if not url or not rel_path:
                    logger.warning(f"[SkillService] 添加：跳过无效文件条目 {file_info}")
                    continue
                dest = os.path.join(tmp_dir, rel_path)
                self._download_file(url, dest)
        except Exception:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

        if os.path.exists(skill_dir):
            shutil.rmtree(skill_dir)
        os.rename(tmp_dir, skill_dir)

        logger.info(f"[SkillService] 添加：技能 '{name}' 通过 url 安装（{len(files)} 个文件）")

    def _add_package(self, name: str, payload: dict) -> None:
        """
        通过下载 zip 归档并解压来安装技能。

        如果归档包含单个顶层目录，则直接使用该目录作为技能文件夹；
        否则创建一个以技能命名的新目录来存放解压后的内容。
        """
        files = payload.get("files", [])
        if not files or not files[0].get("url"):
            raise ValueError("包 url 不能为空")

        url = files[0]["url"]
        skill_dir = self._safe_skill_dir(name)

        with tempfile.TemporaryDirectory() as tmp_dir:
            zip_path = os.path.join(tmp_dir, "package.zip")
            self._download_file(url, zip_path)

            if not zipfile.is_zipfile(zip_path):
                raise ValueError(f"下载的文件不是有效的 zip 归档: {url}")

            extract_dir = os.path.join(tmp_dir, "extracted")
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            # 确定实际的内容根目录。
            # 如果 zip 有单个顶层目录，则使用其内容，
            # 以便技能文件夹保持整洁（没有多余的嵌套）。
            top_items = [
                item for item in os.listdir(extract_dir)
                if not item.startswith(".")
            ]
            if len(top_items) == 1:
                single = os.path.join(extract_dir, top_items[0])
                if os.path.isdir(single):
                    extract_dir = single

            if os.path.exists(skill_dir):
                shutil.rmtree(skill_dir)
            shutil.copytree(extract_dir, skill_dir)

        logger.info(f"[SkillService] 添加：技能 '{name}' 通过包安装（{url}）")

    # ------------------------------------------------------------------
    # 打开 / 关闭（启用 / 禁用）
    # ------------------------------------------------------------------
    def open(self, payload: dict) -> None:
        """
        按名称启用技能。

        :param payload: {"name": "skill_name"}
        """
        name = payload.get("name")
        if not name:
            raise ValueError("技能名称不能为空")
        self.manager.set_skill_enabled(name, enabled=True)
        logger.info(f"[SkillService] 打开：技能 '{name}' 已启用")

    def close(self, payload: dict) -> None:
        """
        按名称禁用技能。

        :param payload: {"name": "skill_name"}
        """
        name = payload.get("name")
        if not name:
            raise ValueError("技能名称不能为空")
        self.manager.set_skill_enabled(name, enabled=False)
        logger.info(f"[SkillService] 关闭：技能 '{name}' 已禁用")

    # ------------------------------------------------------------------
    # 删除
    # ------------------------------------------------------------------
    def delete(self, payload: dict) -> None:
        """
        通过完全删除技能目录来移除技能。

        :param payload: {"name": "skill_name"}
        """
        name = payload.get("name")
        if not name:
            raise ValueError("技能名称不能为空")

        skill_dir = self._safe_skill_dir(name)
        if os.path.exists(skill_dir):
            shutil.rmtree(skill_dir)
            logger.info(f"[SkillService] 删除：已移除目录 {skill_dir}")
        else:
            logger.warning(f"[SkillService] 删除：技能目录未找到: {skill_dir}")

        # 刷新时将自动从配置中移除已删除的技能
        self.manager.refresh_skills()
        logger.info(f"[SkillService] 删除：技能 '{name}' 已删除")

    # ------------------------------------------------------------------
    # 分发 - 协议消息的单一入口点
    # ------------------------------------------------------------------
    def dispatch(self, action: str, payload: Optional[dict] = None) -> dict:
        """
        分发技能管理操作并返回协议兼容的响应字典。

        :param action: query / add / open / close / delete 之一
        :param payload: 特定于操作的负载（查询时可以为 None）
        :return: 包含 action、code、message、payload 的字典
        """
        payload = payload or {}
        try:
            if action == "query":
                result_payload = self.query()
                return {"action": action, "code": 200, "message": "success", "payload": result_payload}
            elif action == "add":
                self.add(payload)
            elif action == "open":
                self.open(payload)
            elif action == "close":
                self.close(payload)
            elif action == "delete":
                self.delete(payload)
            else:
                return {"action": action, "code": 400, "message": f"未知操作: {action}", "payload": None}
            return {"action": action, "code": 200, "message": "success", "payload": None}
        except Exception as e:
            logger.error(f"[SkillService] 分发错误: action={action}, error={e}")
            return {"action": action, "code": 500, "message": str(e), "payload": None}

    # ------------------------------------------------------------------
    # 内部辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _download_file(url: str, dest: str):
        """
        从 *url* 下载文件并保存到 *dest*。

        :param url: 远程文件 URL
        :param dest: 本地目标路径
        """
        if requests is None:
            raise RuntimeError("下载技能文件需要 requests 库")

        dest_dir = os.path.dirname(dest)
        if dest_dir:
            os.makedirs(dest_dir, exist_ok=True)

        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        with open(dest, "wb") as f:
            f.write(resp.content)
        logger.debug(f"[SkillService] 已下载 {url} -> {dest}")
