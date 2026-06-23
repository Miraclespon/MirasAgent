"""
文件编辑的差异对比工具
提供模糊匹配和差异对比生成功能
"""

import difflib
import re
from typing import Optional, Tuple


def strip_bom(text: str) -> Tuple[str, str]:
    """
    移除 BOM（字节顺序标记）

    :param text: 原始文本
    :return: (BOM, 移除 BOM 后的文本)
    """
    if text.startswith('\ufeff'):
        return '\ufeff', text[1:]
    return '', text


def detect_line_ending(text: str) -> str:
    """
    检测换行符类型

    :param text: 文本内容
    :return: 换行符类型（'\r\n' 或 '\n'）
    """
    if '\r\n' in text:
        return '\r\n'
    return '\n'


def normalize_to_lf(text: str) -> str:
    """
    将所有换行符规范化为 LF (\n)

    :param text: 原始文本
    :return: 规范化后的文本
    """
    return text.replace('\r\n', '\n').replace('\r', '\n')


def restore_line_endings(text: str, original_ending: str) -> str:
    """
    恢复原始换行符

    :param text: LF 规范化后的文本
    :param original_ending: 原始换行符
    :return: 恢复换行符后的文本
    """
    if original_ending == '\r\n':
        return text.replace('\n', '\r\n')
    return text


def normalize_for_fuzzy_match(text: str) -> str:
    """
    规范文本以用于模糊匹配
    移除多余的空白但保留基本结构

    :param text: 原始文本
    :return: 规范化后的文本
    """
    # 将多个空格压缩为一个
    text = re.sub(r'[ \t]+', ' ', text)
    # 移除行尾空格
    text = re.sub(r' +\n', '\n', text)
    # 移除行首空格（但保留缩进结构，仅移除多余部分）
    lines = text.split('\n')
    normalized_lines = []
    for line in lines:
        # 保留缩进但规范化为单个空格的倍数
        stripped = line.lstrip()
        if stripped:
            indent_count = len(line) - len(stripped)
            # 规范化缩进（将制表符转换为空格）
            normalized_indent = ' ' * indent_count
            normalized_lines.append(normalized_indent + stripped)
        else:
            normalized_lines.append('')
    return '\n'.join(normalized_lines)


class FuzzyMatchResult:
    """模糊匹配结果"""
    
    def __init__(self, found: bool, index: int = -1, match_length: int = 0, content_for_replacement: str = ""):
        self.found = found
        self.index = index
        self.match_length = match_length
        self.content_for_replacement = content_for_replacement


def fuzzy_find_text(content: str, old_text: str) -> FuzzyMatchResult:
    """
    在内容中查找文本，先尝试精确匹配，再尝试模糊匹配

    :param content: 要搜索的内容
    :param old_text: 要查找的文本
    :return: 匹配结果
    """
    # 首先尝试精确匹配
    index = content.find(old_text)
    if index != -1:
        return FuzzyMatchResult(
            found=True,
            index=index,
            match_length=len(old_text),
            content_for_replacement=content
        )
    
    # 尝试模糊匹配
    fuzzy_content = normalize_for_fuzzy_match(content)
    fuzzy_old_text = normalize_for_fuzzy_match(old_text)
    
    index = fuzzy_content.find(fuzzy_old_text)
    if index != -1:
        # 模糊匹配成功，使用规范化后的内容进行替换
        return FuzzyMatchResult(
            found=True,
            index=index,
            match_length=len(fuzzy_old_text),
            content_for_replacement=fuzzy_content
        )
    
    # 未找到
    return FuzzyMatchResult(found=False)


def generate_diff_string(old_content: str, new_content: str) -> dict:
    """
    生成统一格式的差异对比字符串

    :param old_content: 旧内容
    :param new_content: 新内容
    :return: 包含 diff 和首个更改行号的字典
    """
    old_lines = old_content.split('\n')
    new_lines = new_content.split('\n')
    
    # 生成统一格式的 diff
    diff_lines = list(difflib.unified_diff(
        old_lines,
        new_lines,
        lineterm='',
        fromfile='original',
        tofile='modified'
    ))
    
    # 找到第一个更改的行号
    first_changed_line = None
    for line in diff_lines:
        if line.startswith('@@'):
            # 解析 @@ -1,3 +1,3 @@ 格式
            match = re.search(r'@@ -\d+,?\d* \+(\d+)', line)
            if match:
                first_changed_line = int(match.group(1))
                break
    
    diff_string = '\n'.join(diff_lines)
    
    return {
        'diff': diff_string,
        'first_changed_line': first_changed_line
    }
