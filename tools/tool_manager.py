import importlib
import importlib.util
import threading
from pathlib import Path
from typing import Dict, Any, Type
from agent.tools.base_tool import BaseTool
from common.log import logger
from config import conf


def _normalize_mcp_configs(raw) -> list:
    """
    将 MCP 服务器配置转换为内部列表格式。
    支持：
      - 列表格式 (mcp_servers):  [{"name": "x", "type": "stdio", ...}]
      - 字典格式 (mcpServers):   {"x": {"command": "npx", ...}}
    """
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        result = []
        for name, cfg in raw.items():
            entry = {"name": name, **cfg}
            if "type" not in entry:
                entry["type"] = "sse" if "url" in entry else "stdio"
            result.append(entry)
        return result
    return []


class ToolManager:
    """
    工具管理器，用于管理所有工具。
    """
    _instance = None

    def __new__(cls):
        """单例模式，确保只存在一个 ToolManager 实例。"""
        if cls._instance is None:
            cls._instance = super(ToolManager, cls).__new__(cls)
            cls._instance.tool_classes = {}  # 存储工具类而非实例
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        # 仅初始化一次
        if not hasattr(self, 'tool_classes'):
            self.tool_classes = {}  # 存储工具类的字典
        if not hasattr(self, '_mcp_registry'):
            self._mcp_registry = None  # 延迟初始化：仅在配置了 MCP 服务器时创建
        if not hasattr(self, '_mcp_tool_instances'):
            self._mcp_tool_instances: dict = {}  # tool_name -> McpTool 实例
        if not hasattr(self, '_mcp_lock'):
            # 保护 _mcp_loaded 的检查-设置操作，防止并发调用者触发重复的后台加载器
            self._mcp_lock = threading.Lock()
        if not hasattr(self, '_mcp_loaded'):
            # 幂等标志。当第一个加载器被调度时（同步，在 _mcp_lock 内）设为 True。
            # 后续的 _load_mcp_tools() 调用变为空操作，因此每个会话的代理
            # 初始化永远不会重新派生 MCP 子进程。
            self._mcp_loaded = False
        if not hasattr(self, '_mcp_status'):
            # server_name -> "pending" / "ready" / "failed"
            # 在异步加载过程中用于 UI 内省
            self._mcp_status: dict = {}
        if not hasattr(self, '_mcp_signature'):
            # 上次加载时 mcp.json 的 (mtime, sha256)
            # 由 refresh_mcp_if_changed() 使用，当没有任何更改时跳过重新解析
            self._mcp_signature: tuple = (None, None)
        if not hasattr(self, '_mcp_active_configs'):
            # server_name -> 规范化后的配置字典，用于基于差异的重新加载
            self._mcp_active_configs: dict = {}

    def load_tools(self, tools_dir: str = "", config_dict=None):
        """
        从目录和配置中加载工具。

        :param tools_dir: 扫描工具模块的目录
        """
        if tools_dir:
            self._load_tools_from_directory(tools_dir)
            self._configure_tools_from_config()
        else:
            self._load_tools_from_init()
            self._configure_tools_from_config(config_dict)

        self._load_mcp_tools()

    def _load_tools_from_init(self) -> bool:
        """
        从 tools.__init__.__all__ 加载工具类

        :return: 如果成功加载工具则返回 True，否则返回 False
        """
        try:
            # 尝试导入 tools 包
            tools_package = importlib.import_module("agent.tools")

            # 检查 __all__ 是否已定义
            if hasattr(tools_package, "__all__"):
                tool_classes = tools_package.__all__

                # 直接从 tools 包导入每个工具类
                for class_name in tool_classes:
                    try:
                        # 跳过基类
                        if class_name in ["BaseTool", "ToolManager"]:
                            continue

                        # 直接从 tools 包获取类
                        if hasattr(tools_package, class_name):
                            cls = getattr(tools_package, class_name)

                            if (
                                    isinstance(cls, type)
                                    and issubclass(cls, BaseTool)
                                    and cls != BaseTool
                            ):
                                try:
                                    # 跳过需要特殊初始化的工具
                                    if class_name in ["MemorySearchTool", "MemoryGetTool"]:
                                        logger.debug(f"Skipped tool {class_name} (requires memory_manager)")
                                        continue
                                    # McpTool 实例通过 _load_mcp_tools() 动态注册
                                    if class_name == "McpTool":
                                        logger.debug(f"Skipped tool {class_name} (registered dynamically via mcp_servers config)")
                                        continue

                                    # 创建临时实例以获取名称
                                    temp_instance = cls()
                                    tool_name = temp_instance.name
                                    # 存储类，而非实例
                                    self.tool_classes[tool_name] = cls
                                    logger.debug(f"Loaded tool: {tool_name} from class {class_name}")
                                except ImportError as e:
                                    # 处理缺少依赖的情况，提供有帮助的消息
                                    error_msg = str(e)
                                    if "playwright" in error_msg:
                                        logger.warning(
                                            f"[ToolManager] Browser tool not loaded - missing dependencies.\n"
                                            f"  To enable browser tool, run:\n"
                                            f"    pip install playwright\n"
                                            f"    playwright install chromium"
                                        )
                                    elif "markdownify" in error_msg:
                                        logger.warning(
                                            f"[ToolManager] {cls.__name__} not loaded - missing markdownify.\n"
                                            f"  Install with: pip install markdownify"
                                        )
                                    else:
                                        logger.warning(f"[ToolManager] {cls.__name__} not loaded due to missing dependency: {error_msg}")
                                except Exception as e:
                                    logger.error(f"Error initializing tool class {cls.__name__}: {e}")
                    except Exception as e:
                        logger.error(f"Error importing class {class_name}: {e}")

                return len(self.tool_classes) > 0
            return False
        except ImportError:
            logger.warning("Could not import agent.tools package")
            return False
        except Exception as e:
            logger.error(f"Error loading tools from __init__.__all__: {e}")
            return False

    def _load_tools_from_directory(self, tools_dir: str):
        """从目录动态加载工具类"""
        tools_path = Path(tools_dir)

        # 遍历所有 .py 文件
        for py_file in tools_path.rglob("*.py"):
            # 跳过初始化文件和基础工具文件
            if py_file.name in ["__init__.py", "base_tool.py", "tool_manager.py"]:
                continue

            # 获取模块名
            module_name = py_file.stem

            try:
                # 直接从文件加载模块
                spec = importlib.util.spec_from_file_location(module_name, py_file)
                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)

                    # 在模块中查找工具类
                    for attr_name in dir(module):
                        cls = getattr(module, attr_name)
                        if (
                                isinstance(cls, type)
                                and issubclass(cls, BaseTool)
                                and cls != BaseTool
                        ):
                            try:
                                # 跳过记忆工具（它们需要用 memory_manager 进行特殊初始化）
                                if attr_name in ["MemorySearchTool", "MemoryGetTool"]:
                                    logger.debug(f"Skipped tool {attr_name} (requires memory_manager)")
                                    continue

                                # 创建临时实例以获取名称
                                temp_instance = cls()
                                tool_name = temp_instance.name
                                # 存储类，而非实例
                                self.tool_classes[tool_name] = cls
                            except ImportError as e:
                                # 处理缺少依赖的情况，提供有帮助的消息
                                error_msg = str(e)
                                if "playwright" in error_msg:
                                    logger.warning(
                                        f"[ToolManager] Browser tool not loaded - missing dependencies.\n"
                                        f"  To enable browser tool, run:\n"
                                        f"    pip install playwright\n"
                                        f"    playwright install chromium"
                                    )
                                elif "markdownify" in error_msg:
                                    logger.warning(
                                        f"[ToolManager] {cls.__name__} not loaded - missing markdownify.\n"
                                        f"  Install with: pip install markdownify"
                                    )
                                else:
                                    logger.warning(f"[ToolManager] {cls.__name__} not loaded due to missing dependency: {error_msg}")
                            except Exception as e:
                                logger.error(f"Error initializing tool class {cls.__name__}: {e}")
            except Exception as e:
                print(f"Error importing module {py_file}: {e}")

    def _configure_tools_from_config(self, config_dict=None):
        """根据配置文件配置工具类"""
        try:
            # 获取工具配置
            tools_config = config_dict or conf().get("tools", {})

            # 记录已配置但未加载的工具
            missing_tools = []

            # 存储配置以供后续实例化时使用
            self.tool_configs = tools_config

            # 检查哪些已配置的工具缺失
            for tool_name in tools_config:
                if tool_name not in self.tool_classes:
                    missing_tools.append(tool_name)

            # 如果有缺失的工具，记录警告
            if missing_tools:
                for tool_name in missing_tools:
                    if tool_name == "browser":
                        logger.warning(
                            f"[ToolManager] Browser tool is configured but not loaded.\n"
                            f"  To enable browser tool, run:\n"
                            f"    pip install playwright\n"
                            f"    playwright install chromium"
                        )
                    elif tool_name == "google_search":
                        logger.warning(
                            f"[ToolManager] Google Search tool is configured but may need API key.\n"
                            f"  Get API key from: https://serper.dev\n"
                            f"  Configure in config.json: tools.google_search.api_key"
                        )
                    else:
                        logger.warning(f"[ToolManager] Tool '{tool_name}' is configured but could not be loaded.")

        except Exception as e:
            logger.error(f"Error configuring tools from config: {e}")

    def _mcp_json_path(self) -> str:
        import os
        workspace = os.path.expanduser(conf().get("agent_workspace", "~/cow"))
        return os.path.join(workspace, "mcp.json")

    def _read_mcp_json_signature(self):
        """
        返回 ~/cow/mcp.json 的 (mtime, sha256_of_bytes)，无需解析。
        如果文件不存在或不可读，返回 (None, None)。
        足够轻量（一次 stat + 一次小读），可在每次代理初始化时调用。
        """
        import os
        import hashlib
        path = self._mcp_json_path()
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return (None, None)
        try:
            with open(path, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return (mtime, None)
        return (mtime, digest)

    def _load_mcp_configs(self) -> list:
        """
        按优先级加载 MCP 服务器配置：
          1. ~/cow/mcp.json  （支持 mcpServers 和 mcp_servers 键）
          2. config.json 中的 mcp_servers 字段（降级方案）
        """
        import os
        import json as _json

        mcp_json_path = self._mcp_json_path()

        if os.path.exists(mcp_json_path):
            try:
                with open(mcp_json_path, "r", encoding="utf-8") as f:
                    data = _json.load(f)
                raw = data.get("mcpServers") or data.get("mcp_servers") or data
                logger.info(f"[ToolManager] Loading MCP config from {mcp_json_path}")
                return _normalize_mcp_configs(raw)
            except Exception as e:
                logger.warning(f"[ToolManager] Failed to read {mcp_json_path}: {e}, falling back to config.json")

        raw = conf().get("mcp_servers", [])
        return _normalize_mcp_configs(raw)

    def _load_mcp_tools(self):
        """
        在后台线程中触发 MCP 工具加载（幂等）。

        立即返回。首次运行时启动 MCP 服务器（npx、uvx 等）需要
        数秒到数十秒，否则会阻塞代理初始化和用户的第一条消息。
        内置工具无需 MCP 即可正常工作，因此我们让代理立即处理
        流量，让 MCP 服务器在后台上线。每个会话的代理在构造时
        读取当前已就绪的快照，并优雅地忽略其余部分。
        """
        with self._mcp_lock:
            if self._mcp_loaded:
                return
            mcp_servers_config = self._load_mcp_configs()
            # Snapshot the signature now so future refresh_mcp_if_changed()
            # calls can short-circuit when nothing has changed on disk.
            self._mcp_signature = self._read_mcp_json_signature()
            self._mcp_active_configs = {
                cfg.get("name", "<unnamed>"): cfg for cfg in mcp_servers_config
            }
            if not mcp_servers_config:
                # Mark as loaded even when there is nothing to load,
                # so we don't re-read the config file on every call.
                self._mcp_loaded = True
                return

            # 立即标记为 pending，以便 list_mcp_status() 调用者看到
            # 正在进行的状态，而不是空字典。
            for cfg in mcp_servers_config:
                name = cfg.get("name", "<unnamed>")
                self._mcp_status[name] = "pending"

            self._mcp_loaded = True
            threading.Thread(
                target=self._load_mcp_tools_async,
                args=(mcp_servers_config,),
                daemon=True,
                name="mcp-loader",
            ).start()
            logger.info(
                f"[ToolManager] MCP loading started in background "
                f"({len(mcp_servers_config)} server(s) configured)"
            )

    def refresh_mcp_if_changed(self):
        """
        检查 ~/cow/mcp.json 自上次加载以来是否已更改。
        如果已更改，执行基于差异的重新加载：启动新增的服务器，
        关闭已移除的服务器，重启配置被编辑的服务器。
        未更改的服务器继续运行。

        设计为在每次代理创建时调用。快速路径只需一次 os.stat()——
        当没有任何更改时完全免费。
        """
        with self._mcp_lock:
            new_sig = self._read_mcp_json_signature()
            if new_sig == self._mcp_signature:
                return  # no-op fast path

            try:
                new_configs = self._load_mcp_configs()
            except Exception as e:
                logger.warning(f"[ToolManager] MCP reload — failed to parse config: {e}")
                return

            new_by_name = {
                cfg.get("name", "<unnamed>"): cfg for cfg in new_configs
            }
            old_by_name = self._mcp_active_configs

            added = [n for n in new_by_name if n not in old_by_name]
            removed = [n for n in old_by_name if n not in new_by_name]
            changed = [
                n for n in new_by_name
                if n in old_by_name and new_by_name[n] != old_by_name[n]
            ]

            if not (added or removed or changed):
                # 签名变更但内容逻辑上相同
                # （例如用户重新保存文件但未做编辑）。只需同步签名。
                self._mcp_signature = new_sig
                return

            logger.info(
                f"[ToolManager] mcp.json changed — "
                f"adding={added}, removing={removed}, restarting={changed}"
            )

            # 拆除已移除和已更改的服务器（已更改的将在下面重启）
            for name in removed + changed:
                self._teardown_mcp_server(name)

            # 在后台启动新增和已更改的服务器
            to_start = [new_by_name[n] for n in added + changed]
            if to_start:
                for cfg in to_start:
                    self._mcp_status[cfg.get("name", "<unnamed>")] = "pending"
                threading.Thread(
                    target=self._load_mcp_tools_async,
                    args=(to_start,),
                    daemon=True,
                    name="mcp-loader-reload",
                ).start()

            self._mcp_active_configs = new_by_name
            self._mcp_signature = new_sig

    def _teardown_mcp_server(self, server_name: str):
        """关闭一个 MCP 服务器并从注册表中移除其工具。"""
        if self._mcp_registry is None:
            return
        client = None
        with self._mcp_registry._registry_lock:
            client = self._mcp_registry._clients.pop(server_name, None)
        if client is not None:
            try:
                client.shutdown()
            except Exception as e:
                logger.warning(f"[MCP] Error shutting down '{server_name}': {e}")
        # 移除属于该服务器的工具。
        for tool_name in list(self._mcp_tool_instances.keys()):
            tool = self._mcp_tool_instances.get(tool_name)
            if tool is not None and getattr(tool, "server_name", None) == server_name:
                self._mcp_tool_instances.pop(tool_name, None)
        self._mcp_status.pop(server_name, None)

    def _load_mcp_tools_async(self, mcp_servers_config):
        """
        后台工作线程：逐个启动每个 MCP 服务器，并在工具就绪时
        将其发布到 _mcp_tool_instances。

        服务器故障是隔离的——一个故障服务器不会阻塞其他服务器，
        且永远不会从工作线程中抛出异常。
        """
        try:
            from agent.tools.mcp.mcp_client import McpClient, McpClientRegistry
            from agent.tools.mcp.mcp_tool import McpTool

            registry = McpClientRegistry()
            self._mcp_registry = registry

            for cfg in mcp_servers_config:
                server_name = cfg.get("name", "<unnamed>")
                try:
                    client = McpClient(cfg)
                    if not client.initialize():
                        self._mcp_status[server_name] = "failed"
                        logger.warning(
                            f"[MCP] Server '{server_name}' failed to initialize — skipping"
                        )
                        continue

                    tool_schemas = client.list_tools()
                    added = []
                    for schema in tool_schemas:
                        tool_name = schema.get("name", "")
                        if not tool_name:
                            continue
                        mcp_tool = McpTool(client, schema, server_name)
                        # 原子字典赋值是 GIL 安全的；读取者遍历 list() 快照以避免并发修改。
                        self._mcp_tool_instances[tool_name] = mcp_tool
                        added.append(tool_name)

                    # 仅在其工具可见后才将客户端注册到共享注册表中，
                    # 这样调用者永远不会看到半加载的服务器。
                    with registry._registry_lock:
                        registry._clients[server_name] = client
                    self._mcp_status[server_name] = "ready"
                    logger.info(
                        f"[MCP] Server '{server_name}' ready — "
                        f"{len(added)} tool(s): {added}"
                    )
                except Exception as e:
                    self._mcp_status[server_name] = "failed"
                    logger.warning(f"[MCP] Server '{server_name}' load failed: {e}")

            ready = sum(1 for s in self._mcp_status.values() if s == "ready")
            total = len(self._mcp_status)
            logger.info(
                f"[ToolManager] MCP loading complete: "
                f"{ready}/{total} server(s) ready, "
                f"{len(self._mcp_tool_instances)} tool(s) available"
            )
        except Exception as e:
            logger.warning(f"[ToolManager] MCP background loader crashed: {e}")

    def list_mcp_status(self) -> dict:
        """返回 {server_name: status} 快照，用于 UI/调试。"""
        return dict(self._mcp_status)

    def sync_mcp_into_agent(self, agent) -> tuple:
        """
        将活动代理的工具集合与当前 MCP 工具注册表协调一致。

        添加在代理创建后完成加载的工具，
        移除其 MCP 服务器已关闭的工具。代理上的内置工具不受影响。

        处理 CowAgent 使用的两种表示形式：
          - Agent.tools: list[BaseTool]               （默认 Agent 类）
          - AgentStream.tools: dict[str, BaseTool]    （流式代理）

        返回 (added_names, removed_names) 用于日志记录。
        """
        if agent is None or not hasattr(agent, "tools"):
            return ([], [])

        from agent.tools.mcp.mcp_tool import McpTool
        current = self._mcp_tool_instances
        registry_names = set(current.keys())

        agent_tools = agent.tools

        if isinstance(agent_tools, dict):
            agent_mcp_names = {
                name for name, tool in agent_tools.items()
                if isinstance(tool, McpTool)
            }
            added = registry_names - agent_mcp_names
            removed = agent_mcp_names - registry_names
            if not (added or removed):
                return ([], [])
            for name in added:
                agent_tools[name] = current[name]
            for name in removed:
                agent_tools.pop(name, None)

        elif isinstance(agent_tools, list):
            agent_mcp_names = {
                t.name for t in agent_tools if isinstance(t, McpTool)
            }
            added = registry_names - agent_mcp_names
            removed = agent_mcp_names - registry_names
            if not (added or removed):
                return ([], [])
            if removed:
                agent.tools = [
                    t for t in agent_tools
                    if not (isinstance(t, McpTool) and t.name in removed)
                ]
            for name in added:
                agent.tools.append(current[name])

        else:
            return ([], [])

        return (sorted(added), sorted(removed))

    def create_tool(self, name: str) -> BaseTool:
        """
        根据名称获取工具的新实例。

        :param name: 要获取的工具名称。
        :return: 工具的新实例，如果未找到则返回 None。
        """
        tool_class = self.tool_classes.get(name)
        if tool_class:
            # 创建新实例
            tool_instance = tool_class()

            # 如果配置可用，则应用配置
            if hasattr(self, 'tool_configs') and name in self.tool_configs:
                tool_instance.config = self.tool_configs[name]

            return tool_instance

        # 回退到 MCP 工具实例
        mcp_tool = self._mcp_tool_instances.get(name)
        if mcp_tool:
            return mcp_tool

        return None

    def list_tools(self) -> dict:
        """
        获取所有已加载工具的信息。

        :return: 包含工具信息的字典。
        """
        result = {}
        for name, tool_class in self.tool_classes.items():
            # 创建临时实例以获取 schema
            temp_instance = tool_class()
            result[name] = {
                "description": temp_instance.description,
                "parameters": temp_instance.get_json_schema()
            }

        # 包含 MCP 工具实例
        for name, mcp_tool in self._mcp_tool_instances.items():
            result[name] = {
                "description": mcp_tool.description,
                "parameters": mcp_tool.params,
            }

        return result

    def shutdown_mcp(self):
        """关闭所有 MCP 服务器客户端。"""
        if self._mcp_registry:
            self._mcp_registry.shutdown_all()
