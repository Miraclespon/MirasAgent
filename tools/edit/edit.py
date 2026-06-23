"""
编辑工具 - 精确文件编辑
通过精确文本替换编辑文件
"""

import os
from typing import Dict, Any

from agent.tools.base_tool import BaseTool, ToolResult
from common.utils import expand_path
from agent.tools.utils.diff import (
    strip_bom,
    detect_line_ending,
    normalize_to_lf,
    restore_line_endings,
    normalize_for_fuzzy_match,
    fuzzy_find_text,
    generate_diff_string
)


class Edit(BaseTool):
    """精确文件编辑工具"""
    
    name: str = "edit"
    description: str = "Edit a file by replacing exact text, or append to end if oldText is empty. For append: use empty oldText. For replace: oldText must match exactly (including whitespace)."
    
    params: dict = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Path to the file to edit (relative or absolute)"
            },
            "oldText": {
                "type": "string",
                "description": "Text to find and replace. Use empty string to append to end of file. For replacement: must match exactly including whitespace."
            },
            "newText": {
                "type": "string",
                "description": "New text to replace the old text with"
            }
        },
        "required": ["path", "oldText", "newText"]
    }
    
    def __init__(self, config: dict = None):
        self.config = config or {}
        self.cwd = self.config.get("cwd", os.getcwd())
        self.memory_manager = self.config.get("memory_manager", None)
    
    def execute(self, args: Dict[str, Any]) -> ToolResult:
        """
        执行文件编辑操作

        :param args: 包含文件路径、旧文本和新文本
        :return: 操作结果
        """
        path = args.get("path", "").strip()
        old_text = args.get("oldText", "")
        new_text = args.get("newText", "")
        
        if not path:
            return ToolResult.fail("Error: path parameter is required")
        
        # 解析路径
        absolute_path = self._resolve_path(path)

        # 检查文件是否存在
        if not os.path.exists(absolute_path):
            return ToolResult.fail(f"Error: File not found: {path}")
        
        # 检查是否可读/可写
        if not os.access(absolute_path, os.R_OK | os.W_OK):
            return ToolResult.fail(f"Error: File is not readable/writable: {path}")
        
        try:
            # 读取文件
            with open(absolute_path, 'r', encoding='utf-8') as f:
                raw_content = f.read()
            
            # 移除 BOM（LLM 不会在 oldText 中包含不可见的 BOM）
            bom, content = strip_bom(raw_content)
            
            # 检测原始换行符
            original_ending = detect_line_ending(content)
            
            # 规范化为 LF 换行符
            normalized_content = normalize_to_lf(content)
            normalized_old_text = normalize_to_lf(old_text)
            normalized_new_text = normalize_to_lf(new_text)
            
            # 特殊情况：空的 oldText 表示追加到文件末尾
            if not old_text or not old_text.strip():
                # 追加模式：在文件末尾添加 newText
                # 如果文件不以换行符结尾，则在 newText 前添加换行符
                if normalized_content and not normalized_content.endswith('\n'):
                    new_content = normalized_content + '\n' + normalized_new_text
                else:
                    new_content = normalized_content + normalized_new_text
                base_content = normalized_content  # 用于验证
            else:
                # 正常编辑模式：查找并替换
                # 使用模糊匹配查找旧文本（先尝试精确匹配，再尝试模糊匹配）
                match_result = fuzzy_find_text(normalized_content, normalized_old_text)
                
                if not match_result.found:
                    return ToolResult.fail(
                        f"Error: Could not find the exact text in {path}. "
                        "The old text must match exactly including all whitespace and newlines."
                    )
                
                # 计算出现次数（使用模糊规范化后的内容以保持一致性）
                fuzzy_content = normalize_for_fuzzy_match(normalized_content)
                fuzzy_old_text = normalize_for_fuzzy_match(normalized_old_text)
                occurrences = fuzzy_content.count(fuzzy_old_text)
                
                if occurrences > 1:
                    return ToolResult.fail(
                        f"Error: Found {occurrences} occurrences of the text in {path}. "
                        "The text must be unique. Please provide more context to make it unique."
                    )
                
                # 执行替换（使用匹配到的文本位置）
                base_content = match_result.content_for_replacement
                new_content = (
                    base_content[:match_result.index] +
                    normalized_new_text +
                    base_content[match_result.index + match_result.match_length:]
                )
            
            # 验证替换是否实际更改了内容
            if base_content == new_content:
                return ToolResult.fail(
                    f"Error: No changes made to {path}. "
                    "The replacement produced identical content. "
                    "This might indicate an issue with special characters or the text not existing as expected."
                )
            
            # 恢复原始换行符
            final_content = bom + restore_line_endings(new_content, original_ending)
            
            # 写入文件
            with open(absolute_path, 'w', encoding='utf-8') as f:
                f.write(final_content)
            
            # 生成差异对比
            diff_result = generate_diff_string(base_content, new_content)
            
            result = {
                "message": f"Successfully replaced text in {path}",
                "path": path,
                "diff": diff_result['diff'],
                "first_changed_line": diff_result['first_changed_line']
            }
            
            # 如果文件在 memory 目录中，通知记忆管理器
            if self.memory_manager and "memory/" in path:
                try:
                    self.memory_manager.mark_dirty()
                except Exception as e:
                    # 如果记忆通知失败，不要导致编辑失败
                    pass
            
            return ToolResult.success(result)
            
        except UnicodeDecodeError:
            return ToolResult.fail(f"Error: File is not a valid text file (encoding error): {path}")
        except PermissionError:
            return ToolResult.fail(f"Error: Permission denied accessing {path}")
        except Exception as e:
            return ToolResult.fail(f"Error editing file: {str(e)}")
    
    def _resolve_path(self, path: str) -> str:
        """
        将路径解析为绝对路径

        :param path: 相对或绝对路径
        :return: 绝对路径
        """
        # 将 ~ 扩展为用户主目录
        path = expand_path(path)
        if os.path.isabs(path):
            return path
        return os.path.abspath(os.path.join(self.cwd, path))
