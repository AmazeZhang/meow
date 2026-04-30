import ast

with open('meow/runtime.py', 'r', encoding='utf-8') as f:
    source = f.read()

tree = ast.parse(source)

state_methods = [
    "_ensure_session_shape", "current_runtime_identity", "checkpoint_state", "current_checkpoint",
    "invalidate_stale_memory", "evaluate_resume_state", "render_checkpoint_text", "remember",
    "build_tools", "tool_signature", "build_prefix", "_apply_prefix_state", "refresh_prefix",
    "memory_text", "history_text", "feature_enabled", "prompt", "record", "prompt_metadata",
    "_build_prompt_and_metadata", "emit_trace", "capture_workspace_snapshot", "diff_workspace_snapshots",
    "create_checkpoint", "infer_next_step", "update_memory_after_tool", "note_tool",
    "record_process_note_for_tool", "reject_durable_reason", "extract_durable_promotions",
    "promote_durable_memory", "is_secret_env_name", "detected_secret_env_summary", "redact_text", "redact_artifact", "shell_env"
]

engine_methods = [
    "__init__", "from_session", "ask", "run_tool", "repeated_tool_call", "new_task_id", "new_run_id",
    "build_report", "tool_example", "validate_tool", "tool_list_files", "tool_read_file", "tool_search",
    "tool_run_shell", "tool_write_file", "tool_patch_file", "tool_delegate", "approve", "parse",
    "retry_notice", "parse_xml_tool", "parse_attrs", "extract", "extract_raw", "reset", "path"
]

meow_node = None
other_nodes = []

for node in tree.body:
    if isinstance(node, ast.ClassDef) and node.name == 'Meow':
        meow_node = node
    elif isinstance(node, ast.Assign) and len(node.targets) == 1 and getattr(node.targets[0], 'id', '') == 'MiniAgent':
        continue
    else:
        other_nodes.append(node)

state_nodes = []
engine_nodes = []

for node in meow_node.body:
    if isinstance(node, ast.FunctionDef):
        if node.name in state_methods:
            state_nodes.append(node)
        elif node.name in engine_methods:
            engine_nodes.append(node)
        else:
            print("Unknown method:", node.name)
    else:
        print("Unknown node type in Meow class")

state_tree = ast.Module(body=other_nodes + [
    ast.ClassDef(
        name="AgentStateMixin",
        bases=[],
        keywords=[],
        body=state_nodes,
        decorator_list=[]
    )
], type_ignores=[])

engine_tree = ast.Module(body=other_nodes + [
    ast.ClassDef(
        name="Meow",
        bases=[ast.Name(id="AgentStateMixin", ctx=ast.Load())],
        keywords=[],
        body=engine_nodes,
        decorator_list=[]
    ),
    ast.Assign(targets=[ast.Name(id='MiniAgent', ctx=ast.Store())], value=ast.Name(id='Meow', ctx=ast.Load()))
], type_ignores=[])

ast.fix_missing_locations(state_tree)
ast.fix_missing_locations(engine_tree)

with open("meow/core/state.py", "w", encoding="utf-8") as f:
    f.write(ast.unparse(state_tree))

with open("meow/core/engine.py", "w", encoding="utf-8") as f:
    f.write(ast.unparse(engine_tree))
