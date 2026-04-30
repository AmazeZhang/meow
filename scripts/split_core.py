import os
import re

with open("pico/runtime.py", "r", encoding="utf-8") as f:
    lines = f.readlines()

state_methods = [
    "_ensure_session_shape", "current_runtime_identity", "checkpoint_state", "current_checkpoint",
    "invalidate_stale_memory", "evaluate_resume_state", "render_checkpoint_text", "remember",
    "build_tools", "tool_signature", "build_prefix", "_apply_prefix_state", "refresh_prefix",
    "memory_text", "history_text", "feature_enabled", "prompt", "record", "prompt_metadata",
    "_build_prompt_and_metadata", "emit_trace", "capture_workspace_snapshot", "diff_workspace_snapshots",
    "create_checkpoint", "infer_next_step", "update_memory_after_tool", "note_tool",
    "record_process_note_for_tool", "reject_durable_reason", "extract_durable_promotions",
    "promote_durable_memory"
]

engine_methods = [
    "__init__", "from_session", "ask", "run_tool", "repeated_tool_call", "new_task_id", "new_run_id",
    "build_report", "tool_example", "validate_tool", "tool_list_files", "tool_read_file", "tool_search",
    "tool_run_shell", "tool_write_file", "tool_patch_file", "tool_delegate", "approve", "parse",
    "retry_notice", "parse_xml_tool", "parse_attrs", "extract", "extract_raw", "reset", "path"
]

methods = {}
current_method = None
current_body = []
header_lines = []

in_pico = False
for line in lines:
    if line.startswith("class Pico:"):
        in_pico = True
        continue
    
    if in_pico:
        # Match def, @classmethod, @staticmethod
        match = re.match(r'^    (?:@\w+\s+)*def (\w+)\(', line) or re.match(r'^    @(\w+)', line) or re.match(r'^    def (\w+)\(', line)
        
        if line.startswith("    def ") or line.startswith("    @"):
            m = re.match(r'^    (?:@\w+\n\s+)?def (\w+)\(', line)
            # handle decorators
            is_decorator = line.startswith("    @")
            if is_decorator:
                current_method = line.strip()[1:] # Temporary
                current_body = [line]
                continue
                
            if current_method and current_method in ["staticmethod", "classmethod"]:
                # This was a decorator
                func_name = re.match(r'^    def (\w+)\(', line).group(1)
                decorator_line = current_body[0]
                current_method = func_name
                current_body = [decorator_line, line]
            else:
                current_method = re.match(r'^    def (\w+)\(', line).group(1)
                current_body = [line]
        elif line.startswith("MiniAgent = Pico"):
            if current_method:
                methods[current_method] = current_body
                current_method = None
            in_pico = False
        else:
            if current_method is not None:
                current_body.append(line)
            else:
                pass # class level stuff
    else:
        if not line.startswith("MiniAgent = Pico"):
            header_lines.append(line)

if current_method:
    methods[current_method] = current_body

state_code = []
engine_code = []

for m in state_methods:
    if m in methods:
        state_code.extend(methods[m])

for m in engine_methods:
    if m in methods:
        engine_code.extend(methods[m])

with open("pico/core/state.py", "w", encoding="utf-8") as f:
    f.writelines(header_lines)
    f.write("\nclass AgentStateMixin:\n")
    f.writelines(state_code)

with open("pico/core/engine.py", "w", encoding="utf-8") as f:
    f.writelines(header_lines)
    f.write("\nclass Pico(AgentStateMixin):\n")
    f.writelines(engine_code)
    f.write("\nMiniAgent = Pico\n")
