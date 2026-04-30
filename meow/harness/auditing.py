import json
from ..utils.render import render_tool_call, render_approval_prompt


def approve(policy, read_only, name, args):
    if read_only:
        return False
    if policy == "auto":
        return True
    if policy == "never":
        return False
    try:
        # 先渲染工具调用框，再渲染审批提示
        print(render_tool_call(name, args))
        prompt = render_approval_prompt(name, args)
        answer = input(prompt)
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}
