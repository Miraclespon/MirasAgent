"""
上下文压缩效果演示 — 模拟多轮 agent 对话，展示压缩前后的样子。

运行: python -m test.compact.demo
"""

import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from memory.pipeline import ContextCompressor
from memory.micro_compact import _count_tool_results, collect_tool_results


def build_conversation():
    """模拟一次 agent 编程对话：添加登录、密码重置、权限校验功能"""

    return [
        # ═══ 轮1: 添加登录功能 ═══
        {"role": "user", "content": [
            {"type": "text", "text": "给我项目加一个登录功能，用 argon2-cffi 做密码哈希，不要用 bcrypt"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "text", "text": "我先看看现有项目结构和 auth 模块。"},
            {"type": "tool_use", "name": "glob", "input": {"pattern": "**/*.py"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "g01",
             "content": "auth.py\nmain.py\nconfig.py\nmodels.py\nutils.py\ntemplates/base.html\ntemplates/login.html"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "read", "input": {"path": "auth.py"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "r01", "content": (
                "# auth.py — 认证模块\n"
                "from bcrypt import hashpw, checkpw, gensalt\n\n\n"
                "def login(username, password):\n"
                "    user = db.find_user(username)\n"
                "    if not user:\n"
                "        return False, '用户不存在'\n"
                "    if not checkpw(password.encode(), user.password_hash.encode()):\n"
                "        return False, '密码错误'\n"
                "    session.create(user.id)\n"
                "    return True, user\n\n\n"
                "def register(username, password, email):\n"
                "    hashed = hashpw(password.encode(), gensalt()).decode()\n"
                "    return db.create_user(username, hashed, email)\n"
            )}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "auth.py",
                "old_text": "from bcrypt import hashpw, checkpw, gensalt",
                "new_text": "from argon2 import PasswordHasher\nfrom argon2.exceptions import VerifyMismatchError\n\nph = PasswordHasher(time_cost=2, memory_cost=102400, parallelism=4)"
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e01", "content": "Edited auth.py — 已将 bcrypt 替换为 argon2 PasswordHasher"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "auth.py",
                "old_text": "    if not checkpw(password.encode(), user.password_hash.encode()):\n        return False, '密码错误'",
                "new_text": "    try:\n        ph.verify(user.password_hash, password)\n    except VerifyMismatchError:\n        return False, '密码错误'"
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e02", "content": "Edited auth.py — login 函数改用 argon2 验证"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "auth.py",
                "old_text": "    hashed = hashpw(password.encode(), gensalt()).decode()",
                "new_text": "    hashed = ph.hash(password)"
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e03", "content": "Edited auth.py — register 函数改用 argon2 哈希"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "bash", "input": {"command": "python -m pytest test_auth.py -v -q 2>&1 | tail -15"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "b01", "content": (
                "test_login_valid_user ............. PASSED\n"
                "test_login_wrong_password ......... PASSED\n"
                "test_login_nonexistent_user ....... PASSED\n"
                "test_register_new_user ............ PASSED\n"
                "test_register_duplicate ........... PASSED\n"
                "test_password_hash_strength ....... PASSED\n\n"
                "6 passed in 0.52s"
            )}
        ]},
        {"role": "assistant", "stop_reason": "end_turn", "content": [
            {"type": "text", "text": "已将 bcrypt 完全替换为 argon2-cffi (time_cost=2, memory_cost=102400)，login 和 register 两个函数都改用 argon2，6个测试全部通过。"}
        ]},

        # ═══ 轮2: 添加密码重置 ═══
        {"role": "user", "content": [
            {"type": "text", "text": "再加上密码重置功能。用户输入邮箱后发送重置链接，令牌用 secrets.token_urlsafe(32) 生成，24小时过期。还要在 config.py 里加 RESET_TOKEN_EXPIRY = 86400"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "read", "input": {"path": "auth.py"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "r02", "content": (
                "# auth.py — 认证模块 (argon2 版本)\n"
                "from argon2 import PasswordHasher\n"
                "from argon2.exceptions import VerifyMismatchError\n\n"
                "ph = PasswordHasher(time_cost=2, memory_cost=102400, parallelism=4)\n\n\n"
                "def login(username, password):\n"
                "    user = db.find_user(username)\n"
                "    if not user:\n"
                "        return False, '用户不存在'\n"
                "    try:\n"
                "        ph.verify(user.password_hash, password)\n"
                "    except VerifyMismatchError:\n"
                "        return False, '密码错误'\n"
                "    session.create(user.id)\n"
                "    return True, user\n\n\n"
                "def register(username, password, email):\n"
                "    hashed = ph.hash(password)\n"
                "    return db.create_user(username, hashed, email)\n"
            )}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "auth.py",
                "old_text": "    return db.create_user(username, hashed, email)",
                "new_text": (
                    "    return db.create_user(username, hashed, email)\n\n\n"
                    "def request_password_reset(email):\n"
                    "    \"\"\"生成密码重置令牌，发送重置邮件。\n"
                    "    令牌24小时后过期。\"\"\"\n"
                    "    import secrets\n"
                    "    import time as _time\n"
                    "    user = db.find_user_by_email(email)\n"
                    "    if not user:\n"
                    "        return None  # 不暴露用户是否存在\n"
                    "    token = secrets.token_urlsafe(32)\n"
                    "    expires = int(_time.time()) + 86400\n"
                    "    db.save_reset_token(user.id, token, expires)\n"
                    "    send_reset_email(email, token)\n"
                    "    return True\n\n\n"
                    "def reset_password(token, new_password):\n"
                    "    \"\"\"用令牌重置密码。\"\"\"\n"
                    "    import time as _time\n"
                    "    record = db.find_reset_token(token)\n"
                    "    if not record or record['expires'] < _time.time():\n"
                    "        return False, '令牌无效或已过期'\n"
                    "    hashed = ph.hash(new_password)\n"
                    "    db.update_password(record['user_id'], hashed)\n"
                    "    db.delete_reset_token(token)\n"
                    "    return True, '密码已重置'"
                )
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e04", "content": "Edited auth.py — 添加了 request_password_reset() 和 reset_password() 两个函数"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "config.py",
                "old_text": "SESSION_TIMEOUT = 3600",
                "new_text": "SESSION_TIMEOUT = 3600\nRESET_TOKEN_EXPIRY = 86400  # 24小时"
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e05", "content": "Edited config.py — 添加了 RESET_TOKEN_EXPIRY = 86400"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "bash", "input": {"command": "python -m pytest test_auth.py test_reset.py -v -q 2>&1 | tail -15"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "b02", "content": (
                "test_login_valid_user ............. PASSED\n"
                "test_login_wrong_password ......... PASSED\n"
                "test_register_new_user ............ PASSED\n"
                "test_reset_password ............... FAILED — ImportError: send_reset_email not defined\n\n"
                "3 passed, 1 failed in 0.48s"
            )}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "utils.py",
                "old_text": "# Email utilities — placeholder",
                "new_text": (
                    "import smtplib\n"
                    "from email.mime.text import MIMEText\n"
                    "from config import SMTP_HOST, SMTP_PORT, SMTP_USER\n\n\n"
                    "def send_reset_email(to_email, token):\n"
                    "    \"\"\"发送密码重置邮件。\"\"\"\n"
                    "    reset_url = f'https://example.com/reset?token={token}'\n"
                    "    msg = MIMEText(f'点击以下链接重置密码:\\n{reset_url}\\n\\n链接24小时有效。')\n"
                    "    msg['Subject'] = '密码重置请求'\n"
                    "    msg['From'] = SMTP_USER\n"
                    "    msg['To'] = to_email\n"
                    "    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:\n"
                    "        server.starttls()\n"
                    "        server.login(SMTP_USER, '***')\n"
                    "        server.send_message(msg)\n"
                )
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e06", "content": "Edited utils.py — 实现了 send_reset_email 函数"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "bash", "input": {"command": "python -m pytest test_auth.py test_reset.py -v -q 2>&1 | tail -15"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "b03", "content": (
                "test_login_valid_user ............. PASSED\n"
                "test_login_wrong_password ......... PASSED\n"
                "test_register_new_user ............ PASSED\n"
                "test_reset_password ............... PASSED\n"
                "test_reset_expired_token .......... PASSED\n"
                "test_reset_invalid_token .......... PASSED\n\n"
                "6 passed in 0.61s"
            )}
        ]},
        {"role": "assistant", "stop_reason": "end_turn", "content": [
            {"type": "text", "text": "密码重置功能完成：添加了 request_password_reset() 和 reset_password()，实现了 send_reset_email()，config.py 添加了 RESET_TOKEN_EXPIRY=86400，全部6个测试通过。"}
        ]},

        # ═══ 轮3: 添加权限校验 ═══
        {"role": "user", "content": [
            {"type": "text", "text": "现在给 admin.py 添加权限校验装饰器 require_admin，只有 role=='admin' 的用户才能访问管理路由。未授权返回 403 并显示中文'您没有权限访问此页面'"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "read", "input": {"path": "admin.py"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "r03", "content": (
                "# admin.py — 管理后台\n"
                "from flask import Blueprint, render_template\n"
                "from models import User\n"
                "admin_bp = Blueprint('admin', __name__, url_prefix='/admin')\n\n\n"
                "@admin_bp.route('/')\n"
                "def admin_dashboard():\n"
                "    \"\"\"管理后台首页 — 显示系统概况。\"\"\"\n"
                "    stats = {'users': User.count(), 'orders': 0}\n"
                "    return render_template('admin/dashboard.html', stats=stats)\n\n\n"
                "@admin_bp.route('/users')\n"
                "def admin_users():\n"
                "    \"\"\"用户管理页 — 列出所有用户。\"\"\"\n"
                "    users = User.query.all()\n"
                "    return render_template('admin/users.html', users=users)\n\n\n"
                "@admin_bp.route('/settings')\n"
                "def admin_settings():\n"
                "    \"\"\"系统设置页。\"\"\"\n"
                "    return render_template('admin/settings.html')\n"
            )}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "admin.py",
                "old_text": (
                    "# admin.py — 管理后台\n"
                    "from flask import Blueprint, render_template\n"
                    "from models import User\n"
                    "admin_bp = Blueprint('admin', __name__, url_prefix='/admin')"
                ),
                "new_text": (
                    "# admin.py — 管理后台 (需管理员权限)\n"
                    "from flask import Blueprint, render_template, abort\n"
                    "from functools import wraps\n"
                    "from flask_login import current_user\n"
                    "from models import User\n"
                    "admin_bp = Blueprint('admin', __name__, url_prefix='/admin')\n\n\n"
                    "def require_admin(f):\n"
                    "    \"\"\"装饰器：要求当前用户具有 admin 角色。\n"
                    "    未登录 → 401，角色不符 → 403。\"\"\"\n"
                    "    @wraps(f)\n"
                    "    def decorated(*args, **kwargs):\n"
                    "        if not current_user.is_authenticated:\n"
                    "            abort(401)\n"
                    "        if current_user.role != 'admin':\n"
                    "            abort(403, description='您没有权限访问此页面')\n"
                    "        return f(*args, **kwargs)\n"
                    "    return decorated"
                )
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e07", "content": "Edited admin.py — 添加了 require_admin 装饰器"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "admin.py",
                "old_text": "@admin_bp.route('/')\ndef admin_dashboard():",
                "new_text": "@admin_bp.route('/')\n@require_admin\ndef admin_dashboard():"
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e08", "content": "Edited admin.py — admin_dashboard 添加 @require_admin"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "admin.py",
                "old_text": "@admin_bp.route('/users')\ndef admin_users():",
                "new_text": "@admin_bp.route('/users')\n@require_admin\ndef admin_users():"
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e09", "content": "Edited admin.py — admin_users 添加 @require_admin"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "admin.py",
                "old_text": "@admin_bp.route('/settings')\ndef admin_settings():",
                "new_text": "@admin_bp.route('/settings')\n@require_admin\ndef admin_settings():"
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e10", "content": "Edited admin.py — admin_settings 添加 @require_admin"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "bash", "input": {"command": "python -m pytest test_admin.py -v -q 2>&1 | tail -15"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "b04", "content": (
                "test_admin_dashboard_as_admin ........ PASSED\n"
                "test_admin_dashboard_as_user ......... PASSED (返回403)\n"
                "test_admin_dashboard_anonymous ....... PASSED (返回401)\n"
                "test_admin_users_as_admin ............ PASSED\n"
                "test_admin_users_as_user ............. PASSED (返回403)\n"
                "test_admin_settings_as_admin ......... PASSED\n"
                "test_admin_settings_as_user .......... PASSED (返回403)\n\n"
                "7 passed in 0.73s"
            )}
        ]},
        {"role": "assistant", "stop_reason": "end_turn", "content": [
            {"type": "text", "text": "权限校验完成：添加了 require_admin 装饰器，admin 的三个路由都加上了 @require_admin。未登录返回 401，非 admin 角色返回 403 '您没有权限访问此页面'。7个测试全部通过。"}
        ]},

        # ═══ 轮4: 错误处理优化 ═══
        {"role": "user", "content": [
            {"type": "text", "text": "auth.py 的 login 函数在 argon2 验证失败时需要更好的错误日志，用 logging.warning 记录失败尝试的 IP 和用户名"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "read", "input": {"path": "auth.py", "limit": 20}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "r04", "content": (
                "def login(username, password):\n"
                "    user = db.find_user(username)\n"
                "    if not user:\n"
                "        return False, '用户不存在'\n"
                "    try:\n"
                "        ph.verify(user.password_hash, password)\n"
                "    except VerifyMismatchError:\n"
                "        return False, '密码错误'\n"
                "    session.create(user.id)\n"
                "    return True, user"
            )}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "auth.py",
                "old_text": (
                    "    try:\n        ph.verify(user.password_hash, password)\n    except VerifyMismatchError:\n        return False, '密码错误'"
                ),
                "new_text": (
                    "    try:\n"
                    "        ph.verify(user.password_hash, password)\n"
                    "    except VerifyMismatchError:\n"
                    "        import logging\n"
                    "        from flask import request\n"
                    "        logging.warning(\n"
                    "            f'登录失败: username={username}, ip={request.remote_addr}')\n"
                    "        return False, '密码错误'"
                )
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e11", "content": "Edited auth.py — 添加了 logging.warning 记录登录失败"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "bash", "input": {"command": "python -m pytest test_auth.py -v -q 2>&1 | tail -10"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "b05", "content": "6 passed in 0.51s"}
        ]},
        {"role": "assistant", "stop_reason": "end_turn", "content": [
            {"type": "text", "text": "已为 login 函数的 argon2 验证失败添加 logging.warning，记录失败尝试的 IP 和用户名。6个测试仍然全部通过。"}
        ]},

        # ═══ 轮5: 会话管理 ═══
        {"role": "user", "content": [
            {"type": "text", "text": "最后，给 session 模块加一个 remember_me 功能，如果用户勾选了'记住我'，session 有效期设为 30 天而不是默认的 SESSION_TIMEOUT"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "read", "input": {"path": "session.py"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "r05", "content": (
                "# session.py\n"
                "import time\n"
                "from config import SESSION_TIMEOUT\n\n\n"
                "class Session:\n"
                "    def create(self, user_id):\n"
                "        self.user_id = user_id\n"
                "        self.expires = int(time.time()) + SESSION_TIMEOUT\n"
                "        self.save()\n"
            )}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "edit", "input": {
                "path": "session.py",
                "old_text": (
                    "    def create(self, user_id):\n"
                    "        self.user_id = user_id\n"
                    "        self.expires = int(time.time()) + SESSION_TIMEOUT\n"
                    "        self.save()"
                ),
                "new_text": (
                    "    REMEMBER_ME_DAYS = 30\n\n"
                    "    def create(self, user_id, remember_me=False):\n"
                    "        self.user_id = user_id\n"
                    "        timeout = (self.REMEMBER_ME_DAYS * 86400\n"
                    "                   if remember_me else SESSION_TIMEOUT)\n"
                    "        self.expires = int(time.time()) + timeout\n"
                    "        self.session_type = 'persistent' if remember_me else 'temporary'\n"
                    "        self.save()"
                )
            }}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "e12", "content": "Edited session.py — create() 添加了 remember_me 参数"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "bash", "input": {"command": "python -m pytest test_session.py -v -q 2>&1 | tail -10"}}
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "b06", "content": (
                "test_session_create ............... PASSED\n"
                "test_session_remember_me .......... PASSED\n"
                "test_session_expiry ............... PASSED\n\n"
                "3 passed in 0.34s"
            )}
        ]},
        {"role": "assistant", "stop_reason": "end_turn", "content": [
            {"type": "text", "text": "remember_me 功能已实现：session.create() 支持 remember_me 参数，勾选后有效期 30 天。3个测试全部通过。"}
        ]},
    ]


def describe(msg, i, show_tool_content=False):
    """一行描述一条消息"""
    role = msg.get("role", "?")
    content = msg.get("content", [])
    if not isinstance(content, list):
        return f" [{i:02d}] {role}: {str(content)[:80]}"

    for block in content:
        t = block.get("type", "") if isinstance(block, dict) else getattr(block, "type", "")
        if t == "text" and role == "user":
            text = block.get("text", "") if isinstance(block, dict) else getattr(block, "text", "")
            return f" [{i:02d}] \033[36mUser     \033[0m {text[:100]}"
        if t == "text" and role == "assistant":
            text = block.get("text", "") if isinstance(block, dict) else getattr(block, "text", "")
            return f" [{i:02d}] \033[33mAssistant\033[0m {text[:100]}"
        if t == "tool_use":
            name = block.get("name", "?") if isinstance(block, dict) else getattr(block, "name", "?")
            inp = block.get("input", {}) if isinstance(block, dict) else getattr(block, "input", {})
            path = inp.get("path", inp.get("command", inp.get("pattern", "")))[:50]
            return f" [{i:02d}] \033[35mtool_use \033[0m {name}: {path}"
        if t == "tool_result":
            tid = block.get("tool_use_id", "?")[:4] if isinstance(block, dict) else getattr(block, "tool_use_id", "?")
            c = str(block.get("content", "")) if isinstance(block, dict) else str(getattr(block, "content", ""))
            preview = c.replace("\n", " ")[:70]
            return f" [{i:02d}] \033[90mresult   \033[0m [{tid}] {preview}"
    return f" [{i:02d}] {role}"


def print_before(msgs):
    """打印压缩前所有消息"""
    print("=" * 75)
    print(f"  压缩前 — {len(msgs)} 条消息, 完整工具调用链")
    print("=" * 75)
    for i, m in enumerate(msgs):
        print(describe(m, i))


def print_stats(label, msgs):
    """打印统计信息"""
    chars = sum(len(str(m)) for m in msgs)
    tool_count = _count_tool_results(msgs)
    print(f"  {label}: {len(msgs)}条消息, {chars:,}字符, ~{chars//4:,}token, {tool_count}个tool_result")


def main():
    msgs = build_conversation()

    # ── 压缩前 ──
    print_before(msgs)
    print()
    print_stats("压缩前", msgs)

    # ── L2 效果预览 ──
    print()
    print("=" * 75)
    print(f"  L1 + L2 之后 (tool_result_budget + compress_turn_to_text_only)")
    print("=" * 75)
    from memory.micro_compact import compress_turn_to_text_only
    after_l2 = compress_turn_to_text_only([dict(m) for m in msgs])
    for i, m in enumerate(after_l2):
        print(describe(m, i))
    print()
    print_stats("L1+L2后", after_l2)
    print("  ↑ L2 效果: 每轮的工具调用链被剥离, 只保留 user原话 + assistant结论")

    # ── L3 效果预览(强制deep以展示摘要注入) ──
    comp_deep = ContextCompressor(model_context_window=5000, max_turns=3)
    print()
    print(f"  自动检测: L2触发(tool_results>20)? {comp_deep._should_light_compress(msgs)} (共{_count_tool_results(msgs)}条)")
    print(f"            L3触发(turns>{comp_deep.max_turns})? {comp_deep._should_deep_compress(msgs)} (共{comp_deep._count_turns(msgs)}轮)")
    print(f"  L2压缩后消息已从58→{len(after_l2)}条, L3边界计算发现token未超限, 不再触发LLM摘要。")
    print(f"  下面用 force_level='deep' 强制运行L3以展示摘要注入效果:")
    print()
    result = comp_deep.compress(msgs, force_level="deep")

    # ── 压缩后 ──
    print()
    print()
    print("=" * 75)
    print(f"  L1 + L2 + L3 之后 — {len(result)} 条消息, 旧轮次→摘要, 新轮次完整保留")
    print("=" * 75)
    for i, m in enumerate(result):
        content = m.get("content", [])
        has_summary = False
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    text = block.get("text", "")
                    if "[System: Summary" in text:
                        has_summary = True
                        # 特殊显示摘要
                        lines = text.split("\n")
                        print(f" [{i:02d}] \033[1;36m═══ 摘要前缀 (旧轮次被压缩为以下摘要) ═══\033[0m")
                        for line in lines:
                            print(f"      {line}")
                        break
        if not has_summary:
            print(describe(m, i))

    print()
    print_stats("压缩后", result)

    # ── 对比 ──
    before_chars = sum(len(str(m)) for m in msgs)
    after_chars = sum(len(str(m)) for m in result)
    saved = before_chars - after_chars
    ratio = (saved / before_chars * 100) if before_chars > 0 else 0
    print()
    print("=" * 75)
    print(f"  效果: {len(msgs)}条 → {len(result)}条, 节省 {saved:,}字符 (~{saved//4:,}token), 减少 {ratio:.0f}%")
    print(f"  保留轮次: 完整工具链不受影响, 旧轮次被摘要替代")
    print("=" * 75)


if __name__ == "__main__":
    main()
