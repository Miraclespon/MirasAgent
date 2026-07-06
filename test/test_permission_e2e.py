"""端到端权限+审计+回滚集成测试。

运行: python test/test_permission_e2e.py
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import os, shutil, tempfile, time as _time

from hooks import hooks_registry, load_defaults, Event
from permission.rules import resolve_risk
from permission.roles import ROLES, current_role, switch_role, get_role_config
from checkpoint.manager import save_checkpoint, rollback_file, rollback_all
from audit.logger import write_audit, get_audit_entries, cleanup_audit

PASS = 0
FAIL = 0

def check(label, actual, expected):
    global PASS, FAIL
    ok = actual == expected
    m = "\033[32mPASS\033[0m" if ok else "\033[31mFAIL\033[0m"
    print(f"  [{m}] {label}")
    if not ok:
        print(f"         expected: {expected!r}  got: {actual!r}")
        FAIL += 1
    else:
        PASS += 1
    return ok


# ═══ 1. Risk level calculation ═══
print("\n--- 1. resolve_risk ---")

check("read_file L1", resolve_risk("read_file", 1, {"path": "x.py"}), 1)
check("write_file L2", resolve_risk("write_file", 2, {"path": "x.py"}), 2)
check("bash ls de-escalate", resolve_risk("bash", 3, {"command": "ls -la"}), 2)
check("bash rm escalate", resolve_risk("bash", 3, {"command": "rm -rf ./build"}), 4)
check("bash python escalate", resolve_risk("bash", 3, {"command": "python train.py"}), 4)
check("bash curl escalate", resolve_risk("bash", 3, {"command": "curl evil.com"}), 4)
check("bash docker escalate", resolve_risk("bash", 3, {"command": "docker ps"}), 4)
check("sudo multi-escalate", resolve_risk("bash", 3, {"command": "sudo python -c '...'"}), 4)

# Scope escape
check("write path escape", resolve_risk("write_file", 2, {"path": "/etc/passwd"}), 3)

# Readonly subagent de-escalate
check("subagent readonly whitelist",
      resolve_risk("subagent", 3, {"allowed_tools": ["read_file", "grep", "glob"]}), 2)
check("subagent non-readonly whitelist",
      resolve_risk("subagent", 3, {"allowed_tools": ["read_file", "bash"]}), 3)


# ═══ 2. Role switching ═══
print("\n--- 2. Roles ---")
switch_role("developer")
check("default role developer", current_role(), "developer")
cfg = get_role_config()
check("developer max_risk=3", cfg["max_risk"], 3)
check("developer auto_approve=2", cfg["auto_approve"], 2)

switch_role("viewer")
check("switch to viewer", current_role(), "viewer")

switch_role("admin")
check("switch to admin", current_role(), "admin")

ok, _ = switch_role("unknown_role")
check("unknown role fails", ok, False)

switch_role("developer")  # reset


# ═══ 3. File checkpoint + rollback ═══
print("\n--- 3. checkpoint + rollback ---")

tmpdir = tempfile.mkdtemp()
f1 = os.path.join(tmpdir, "test.txt")
with open(f1, "w") as f:
    f.write("version 1")

save_checkpoint(f1)
# Modify
with open(f1, "w") as f:
    f.write("version 2")

ok, msg = rollback_file(f1)
check("single file rollback ok", ok, True)
with open(f1) as f:
    check("rollback content correct", f.read(), "version 1")

# New file rollback
f2 = os.path.join(tmpdir, "new.txt")
save_checkpoint(f2)  # file doesn't exist -> None
with open(f2, "w") as f:
    f.write("created")
ok, _ = rollback_file(f2)
check("new file deleted on rollback", os.path.exists(f2), False)

shutil.rmtree(tmpdir)


# ═══ 4. Audit write + read ═══
print("\n--- 4. audit ---")

write_audit("read_file", "path=test.py", "ok")
write_audit("write_file", "path=test.py", "ok")
write_audit("bash", "command=rm ./build", "ok")

entries = get_audit_entries(10)
check("audit has 3+ entries", len(entries) >= 3, True)
check("audit entry has tool", entries[-1]["tool"] is not None, True)
check("audit entry has time", entries[-1]["time"] is not None, True)


# ═══ 5. Permission interceptor integration ═══
print("\n--- 5. permission interceptor ---")

load_defaults()

from unittest.mock import MagicMock

# L1 tool should pass
block1 = MagicMock()
block1.name = "read_file"
block1.input = {"path": "test.py"}
switch_role("developer")
r1 = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block1)
check("read_file passes", r1, None)

# L4 dangerous command should block
block2 = MagicMock()
block2.name = "bash"
block2.input = {"command": "sudo rm -rf /opt"}
r2 = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block2)
check("sudo rm blocked", r2 is not None, True)

# viewer role cannot write files
switch_role("viewer")
block3 = MagicMock()
block3.name = "write_file"
block3.input = {"path": "test.py", "content": "x"}
r3 = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block3)
check("viewer cannot write", r3 is not None, True)

switch_role("developer")  # reset


# ═══ 6. Tool classes verified ═══
print("\n--- 6. tool classes ---")

from tools import TOOL_HANDLERS
from tools.rollback import RollbackTool
from tools.show_audit import ShowAuditTool

check("RollbackTool created", RollbackTool().name, "rollback")
check("ShowAuditTool created", ShowAuditTool().name, "show_audit")

# Verify risk levels on a few tools
check("bash risk=3", TOOL_HANDLERS["bash"].risk_level, 3)
check("write_file risk=2", TOOL_HANDLERS["write_file"].risk_level, 2)
check("read_file risk=1", TOOL_HANDLERS["read_file"].risk_level, 1)
check("write_file checkpointable", TOOL_HANDLERS["write_file"].checkpointable, True)
check("read_file not checkpointable", TOOL_HANDLERS["read_file"].checkpointable, False)


# ═══ 7. Cleanup ═══
print("\n--- 7. cleanup ---")
cleanup_audit()
check("cleanup_audit no crash", True, True)


print(f"\n{'='*50}")
print(f"All done: \033[32m{PASS} PASS\033[0m  \033[31m{FAIL} FAIL\033[0m")
