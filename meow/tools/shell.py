import re
import subprocess
import textwrap
from .base import tool_runner, tool_validator

DANGEROUS_COMMAND_PATTERNS = [
    (re.compile(r'\brm\s+-rf\s+/', re.I), '递归强制删除根目录'),
    (re.compile(r'\brm\s+-rf\s+~', re.I), '递归强制删除用户主目录'),
    (re.compile(r'\brm\s+-rf\s+\$HOME', re.I), '递归强制删除 $HOME'),
    (re.compile(r':\(\)\s*\{', re.I), 'fork 炸弹签名'),
    (re.compile(r'\bdd\s+if=/dev/(zero|random|urandom)\s+of=/dev/sd[a-z]', re.I), '磁盘覆写'),
    (re.compile(r'\bmkfs\.\S+\s+/dev/', re.I), '磁盘格式化'),
    (re.compile(r'\bchmod\s+-R\s+000\s+/', re.I), '递归移除所有权限'),
    (re.compile(r'\b(shutdown|reboot|halt|poweroff)\b', re.I), '系统关机/重启'),
]


def check_dangerous_command(command):
    command = command.strip()
    for pattern, reason in DANGEROUS_COMMAND_PATTERNS:
        if pattern.search(command):
            return reason
    return None


@tool_validator("run_shell")
def validate_run_shell(agent, args):
    command = str(args.get("command", "")).strip()
    if not command:
        raise ValueError("command must not be empty")
    timeout = int(args.get("timeout", 20))
    if timeout < 1 or timeout > 120:
        raise ValueError("timeout must be in [1, 120]")

@tool_runner(
    name="run_shell",
    schema={"command": "str", "timeout": "int=20"},
    description="Run a shell command in the repo root.",
    risky=True,
    example='<tool>{"name":"run_shell","args":{"command":"uv run --with pytest python -m pytest -q","timeout":20}}</tool>'
)
def tool_run_shell(agent, args):
    command = str(args.get("command", "")).strip()
    if not command:
        raise ValueError("command must not be empty")
    timeout = int(args.get("timeout", 20))
    if timeout < 1 or timeout > 120:
        raise ValueError("timeout must be in [1, 120]")
    danger = check_dangerous_command(command)
    if danger is not None:
        raise ValueError(f'dangerous command blocked by safety guard\nreason: {danger}\ncommand: {command}\ntip: Use safe file operations (write_file, patch_file) instead of raw shell commands for destructive operations.')
    result = subprocess.run(
        command,
        cwd=agent.root,
        shell=True,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=agent.shell_env(),
        encoding="utf-8",
        errors="replace",
    )
    return textwrap.dedent(
        f"""\
        exit_code: {result.returncode}
        stdout:
        {result.stdout.strip() or "(empty)"}
        stderr:
        {result.stderr.strip() or "(empty)"}
        """
    ).strip()
