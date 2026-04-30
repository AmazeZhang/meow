from functools import partial

# 全局工具注册表
TOOL_REGISTRY = {}
TOOL_EXAMPLES = {}

def tool_runner(name, schema, description, risky=False, example=None):
    """工具注册装饰器。"""
    def decorator(func):
        existing = TOOL_REGISTRY.get(name, {})
        TOOL_REGISTRY[name] = {
            **existing,
            "name": name,
            "schema": schema,
            "description": description,
            "risky": risky,
            "run": func,
        }
        if example:
            TOOL_EXAMPLES[name] = example
        return func
    return decorator

def tool_validator(name):
    """为已注册的工具添加验证函数的装饰器。"""
    def decorator(func):
        existing = TOOL_REGISTRY.get(name, {})
        existing["validate"] = func
        TOOL_REGISTRY[name] = existing
        return func
    return decorator

def build_tool_registry(agent):
    """为具体 agent 实例构建绑定的工具列表。"""
    tools = {}
    for name, spec in TOOL_REGISTRY.items():
        if name == "delegate" and agent.depth >= agent.max_depth:
            continue
        if "run" not in spec:
            continue
        tools[name] = {
            "schema": spec["schema"],
            "risky": spec["risky"],
            "description": spec["description"],
            "run": partial(spec["run"], agent)
        }
    return tools

def tool_example(name):
    return TOOL_EXAMPLES.get(name, "")

def validate_tool(agent, name, args):
    args = args or {}
    spec = TOOL_REGISTRY.get(name)
    if not spec or "run" not in spec:
        return
    validator = spec.get("validate")
    if validator:
        validator(agent, args)
