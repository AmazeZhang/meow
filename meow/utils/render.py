"""终端富文本渲染器。

用 ANSI 转义码在终端里渲染类似 Claude Code 风格的输出：
彩色工具调用框、语法高亮式的回复排版、进度指示等。
"""

import os
import re
import sys
import shutil

# ── ANSI 色彩常量 ─────────────────────────────────────────────
# 只在 stdout 是真实终端时启用颜色
_NO_COLOR = os.environ.get("NO_COLOR") or not hasattr(sys.stdout, "isatty") or not sys.stdout.isatty()


def _sgr(code: str) -> str:
    return "" if _NO_COLOR else f"\033[{code}m"


# 基础色
RESET   = _sgr("0")
BOLD    = _sgr("1")
DIM     = _sgr("2")
ITALIC  = _sgr("3")
UNDERLINE = _sgr("4")

# 前景色
BLACK   = _sgr("30")
RED     = _sgr("31")
GREEN   = _sgr("32")
YELLOW  = _sgr("33")
BLUE    = _sgr("34")
MAGENTA = _sgr("35")
CYAN    = _sgr("36")
WHITE   = _sgr("37")

# 亮色
BRIGHT_BLACK   = _sgr("90")
BRIGHT_RED     = _sgr("91")
BRIGHT_GREEN   = _sgr("92")
BRIGHT_YELLOW  = _sgr("93")
BRIGHT_BLUE    = _sgr("94")
BRIGHT_MAGENTA = _sgr("95")
BRIGHT_CYAN    = _sgr("96")
BRIGHT_WHITE   = _sgr("97")

# 背景色
BG_BLACK   = _sgr("40")
BG_RED     = _sgr("41")
BG_GREEN   = _sgr("42")
BG_YELLOW  = _sgr("43")
BG_BLUE    = _sgr("44")
BG_MAGENTA = _sgr("45")
BG_CYAN    = _sgr("46")
BG_WHITE   = _sgr("47")

# 256 色
def fg256(n: int) -> str:
    return _sgr(f"38;5;{n}")

def bg256(n: int) -> str:
    return _sgr(f"48;5;{n}")


# ── 语义色彩 ──────────────────────────────────────────────────
TOOL_NAME   = BOLD + BRIGHT_CYAN
TOOL_BORDER = fg256(240)        # 暗灰
TOOL_ARGS   = YELLOW
TOOL_RESULT  = DIM + WHITE
AGENT_LABEL = BOLD + BRIGHT_MAGENTA
USER_LABEL  = BOLD + BRIGHT_GREEN
ERROR_LABEL = BOLD + BRIGHT_RED
WARN_LABEL  = BOLD + BRIGHT_YELLOW
INFO_LABEL  = BOLD + BRIGHT_BLUE
DIM_TEXT    = DIM
PROMPT_ARROW = BOLD + BRIGHT_GREEN
ANSWER_TEXT  = RESET


# ── 终端宽度 ──────────────────────────────────────────────────
def term_width() -> int:
    return min(shutil.get_terminal_size((80, 24)).columns, 120)


# ── 基本渲染工具 ──────────────────────────────────────────────
def styled(text: str, *styles: str) -> str:
    """给文本包裹 ANSI 样式。"""
    if _NO_COLOR:
        return text
    prefix = "".join(styles)
    return f"{prefix}{text}{RESET}"


def hrule(char="─", width=None):
    """画一条水平分割线。"""
    w = width or term_width()
    return styled(char * w, TOOL_BORDER)


def box_line(text: str, width=None, pad=1):
    """在文本两侧加上框线竖杠。"""
    w = width or term_width()
    inner = w - 2 - pad * 2
    # 去掉 ANSI 转义来计算实际宽度
    visible_len = len(re.sub(r"\033\[[0-9;]*m", "", text))
    padding_needed = max(0, inner - visible_len)
    border = styled("│", TOOL_BORDER)
    return f"{border}{' ' * pad}{text}{' ' * (padding_needed + pad)}{border}"


# ── 高层渲染函数 ──────────────────────────────────────────────

def render_welcome(agent, model, host):
    """渲染启动横幅（带颜色的版本）。"""
    w = term_width()
    top    = styled("╭" + "─" * (w - 2) + "╮", TOOL_BORDER)
    bottom = styled("╰" + "─" * (w - 2) + "╯", TOOL_BORDER)
    mid    = styled("├" + "─" * (w - 2) + "┤", TOOL_BORDER)

    cat_art = [
        "      /\\___/\\",
        "     (  o o  )",
        "    /   ^   \\",
        "   /|       |\\",
    ]

    def center_line(text, *styles):
        visible = len(re.sub(r"\033\[[0-9;]*m", "", text))
        inner = w - 4
        left_pad = max(0, (inner - visible) // 2)
        right_pad = max(0, inner - visible - left_pad)
        border = styled("│", TOOL_BORDER)
        return f"{border} {' ' * left_pad}{text}{' ' * right_pad} {border}"

    def kv_row(left_label, left_val, right_label, right_val):
        inner = w - 4
        half = inner // 2
        left = f"{styled(left_label, DIM)} {styled(left_val, BOLD + WHITE)}"
        right = f"{styled(right_label, DIM)} {styled(right_val, BOLD + WHITE)}"
        left_vis = len(left_label) + 1 + len(left_val)
        right_vis = len(right_label) + 1 + len(right_val)
        gap = max(1, inner - left_vis - right_vis)
        border = styled("│", TOOL_BORDER)
        total_vis = left_vis + gap + right_vis
        trail = max(0, inner - total_vis)
        return f"{border} {left}{' ' * gap}{right}{' ' * (trail + 1)}{border}"

    lines = [top]
    for art_line in cat_art:
        lines.append(center_line(styled(art_line, BRIGHT_CYAN)))
    lines.append(center_line(styled("meow", BOLD + BRIGHT_MAGENTA)))
    lines.append(center_line(styled("local coding agent", DIM)))
    lines.append(center_line(styled("calm shell, ready for work", DIM + ITALIC)))
    lines.append(mid)
    lines.append(center_line(""))

    workspace = getattr(agent.workspace, "cwd", ".")
    branch = getattr(agent.workspace, "branch", "?")
    session_id = agent.session.get("id", "?")
    approval = getattr(agent, "approval_policy", "ask")

    lines.append(kv_row("WORKSPACE", str(workspace), "", ""))
    lines.append(kv_row("MODEL", str(model), "BRANCH", str(branch)))
    lines.append(kv_row("APPROVAL", str(approval), "SESSION", str(session_id)))
    lines.append(center_line(""))
    lines.append(bottom)
    return "\n".join(lines)


def render_tool_call(name: str, args: dict):
    """渲染工具调用提示框。"""
    import json
    w = term_width()
    top = styled("┌─", TOOL_BORDER) + styled(f" ⚡ {name} ", TOOL_NAME) + styled("─" * max(0, w - len(name) - 8) + "┐", TOOL_BORDER)
    bottom = styled("└" + "─" * (w - 2) + "┘", TOOL_BORDER)

    lines = [top]
    for key, value in args.items():
        val_str = str(value)
        if len(val_str) > 80:
            val_str = val_str[:77] + "..."
        lines.append(styled("│", TOOL_BORDER) + "  " + styled(key, YELLOW) + styled(": ", DIM) + styled(val_str, WHITE) + RESET)
    lines.append(bottom)
    return "\n".join(lines)


def render_tool_result(name: str, result: str, truncate=20):
    """渲染工具执行结果。"""
    result_lines = result.splitlines()
    shown = result_lines[:truncate]
    remaining = len(result_lines) - truncate

    header = styled(f"  ↳ {name} ", DIM + BRIGHT_CYAN) + styled("result", DIM)
    output = [header]
    for line in shown:
        output.append(styled("    " + line, DIM_TEXT))
    if remaining > 0:
        output.append(styled(f"    ... ({remaining} more lines)", DIM + ITALIC))
    return "\n".join(output)


def render_approval_prompt(name: str, args: dict):
    """渲染审批提示。"""
    import json
    args_str = json.dumps(args, ensure_ascii=False)
    if len(args_str) > 60:
        args_str = args_str[:57] + "..."
    label = styled("? ", WARN_LABEL) + styled("Allow ", WHITE) + styled(name, TOOL_NAME) + styled(f" {args_str}", DIM)
    options = styled(" [y/N] ", BOLD + BRIGHT_YELLOW)
    return label + options


def render_answer(text: str):
    """渲染 Agent 的最终回答，支持简单的 Markdown 渲染。"""
    lines = text.splitlines()
    output = []
    in_code_block = False
    code_lang = ""

    for line in lines:
        # 代码块开始/结束
        if line.strip().startswith("```"):
            if in_code_block:
                output.append(styled("  └" + "─" * 40, fg256(240)))
                in_code_block = False
            else:
                code_lang = line.strip()[3:].strip()
                label = f" {code_lang} " if code_lang else ""
                output.append(styled(f"  ┌─{label}" + "─" * max(0, 40 - len(label)), fg256(240)))
                in_code_block = True
            continue

        if in_code_block:
            # 代码行：用青色
            output.append(styled("  │ ", fg256(240)) + styled(line, BRIGHT_CYAN))
            continue

        # 标题
        if line.startswith("### "):
            output.append(styled(line[4:], BOLD + BRIGHT_YELLOW))
            continue
        if line.startswith("## "):
            output.append(styled(line[3:], BOLD + BRIGHT_MAGENTA))
            continue
        if line.startswith("# "):
            output.append(styled(line[2:], BOLD + BRIGHT_WHITE + UNDERLINE))
            continue

        # 列表项
        if re.match(r"^\s*[-*]\s", line):
            bullet_match = re.match(r"^(\s*)([-*])\s(.*)$", line)
            if bullet_match:
                indent, _, content = bullet_match.groups()
                output.append(indent + styled("• ", BRIGHT_CYAN) + _inline_format(content))
                continue

        # 有序列表
        if re.match(r"^\s*\d+\.\s", line):
            num_match = re.match(r"^(\s*)(\d+\.)\s(.*)$", line)
            if num_match:
                indent, num, content = num_match.groups()
                output.append(indent + styled(num + " ", BRIGHT_YELLOW) + _inline_format(content))
                continue

        # 普通段落
        output.append(_inline_format(line))

    if in_code_block:
        output.append(styled("  └" + "─" * 40, fg256(240)))

    return "\n".join(output)


def _inline_format(text: str) -> str:
    """处理行内格式：**粗体**、`代码`、*斜体*"""
    # 行内代码
    text = re.sub(r"`([^`]+)`", lambda m: styled(m.group(1), BRIGHT_CYAN + bg256(236)), text)
    # 粗体
    text = re.sub(r"\*\*([^*]+)\*\*", lambda m: styled(m.group(1), BOLD + BRIGHT_WHITE), text)
    # 斜体
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", lambda m: styled(m.group(1), ITALIC), text)
    return text


def render_status(message: str, status_type="info"):
    """渲染状态行。"""
    icons = {"info": "●", "ok": "✔", "warn": "⚠", "error": "✘", "spin": "◌"}
    colors = {"info": INFO_LABEL, "ok": BRIGHT_GREEN, "warn": WARN_LABEL, "error": ERROR_LABEL, "spin": DIM}
    icon = icons.get(status_type, "●")
    color = colors.get(status_type, INFO_LABEL)
    return styled(f" {icon} ", color) + styled(message, DIM)


def render_thinking():
    """渲染"正在思考"指示。"""
    return styled(" ◌ ", DIM + BRIGHT_MAGENTA) + styled("thinking...", DIM + ITALIC)


def render_error(message: str):
    """渲染错误信息。"""
    return styled(" ✘ ", ERROR_LABEL) + styled(message, RED)


def render_prompt():
    """渲染用户输入提示符。"""
    return styled("\nmeow", BOLD + BRIGHT_MAGENTA) + styled("> ", BOLD + BRIGHT_GREEN)
