from config import WORKDIR

DENY_LIST = ["rm -rf /", "sudo", "shutdown", "reboot", "mkfs", "dd if="]

PERMISSION_RULES = [
    {"tools": ["write_file", "edit_file"],
     "check": lambda args: not (WORKDIR / args.get("path", "")).resolve().is_relative_to(WORKDIR),
     "message": "Writing outside workspace"},
    {"tools": ["bash"],
     "check": lambda args: any(kw in args.get("command", "") for kw in ["rm ", "del ", "rmdir ", "> /etc/", "chmod 777"]),
     "message": "Potentially destructive command"},
]


def _check_deny_list(command: str) -> str | None:
    for pattern in DENY_LIST:
        if pattern in command:
            return f"Blocked: '{pattern}' is on the deny list"
    return None


def _check_rules(tool_name: str, args: dict) -> str | None:
    for rule in PERMISSION_RULES:
        if tool_name in rule["tools"] and rule["check"](args):
            return rule["message"]
    return None


def _ask_user(tool_name: str, args: dict, reason: str) -> bool:
    print(f"\n[!] {reason}")
    print(f"   Tool: {tool_name}({args})")
    choice = input("   Allow? [y/N] ").strip().lower()
    return choice in ("y", "yes")


def check_permission(block) -> bool:
    if block.name == "bash":
        reason = _check_deny_list(block.input.get("command", ""))
        if reason:
            print(f"\n[BLOCKED] {reason}")
            return False

    reason = _check_rules(block.name, block.input)
    if reason and not _ask_user(block.name, block.input, reason):
        print("Permission denied by user")
        return False

    return True
