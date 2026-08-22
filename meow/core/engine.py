"""Agent 运行时核心逻辑。

Meow 就是包在模型外面的控制循环：负责组 prompt、解析模型输出、
校验并执行工具、写 trace、更新工作记忆，以及在合适的时候停下来。
"""
import json
import os
import re
import textwrap
import uuid
import hashlib
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from .. import memory as memorylib
from .context import ContextManager
from .run_store import RunStore
from .task_state import TaskState
from .state import AgentStateMixin
from .. import tools as toolkit
from ..tools.shell import check_dangerous_command
from ..harness import Guardrails, approve as harness_approve, SECRET_SHAPED_TEXT_PATTERN, REDACTED_VALUE, emit as harness_emit
from ..sensors.workspace import IGNORED_PATH_NAMES, MAX_HISTORY, WorkspaceContext, now
from ..utils.text import clip
DEFAULT_FEATURE_FLAGS = {'memory': True, 'relevant_memory': True, 'context_reduction': True, 'prompt_cache': True}
CHECKPOINT_SCHEMA_VERSION = 'phase1-v1'
CHECKPOINT_NONE_STATUS = 'no-checkpoint'
CHECKPOINT_FULL_VALID_STATUS = 'full-valid'
CHECKPOINT_PARTIAL_STALE_STATUS = 'partial-stale'
CHECKPOINT_WORKSPACE_MISMATCH_STATUS = 'workspace-mismatch'
CHECKPOINT_SCHEMA_MISMATCH_STATUS = 'schema-mismatch'
DURABLE_MEMORY_INTENT_PATTERN = re.compile('(?i)\\b(capture|remember|save|store|persist|note)\\b')
DURABLE_MEMORY_INTENT_ZH_PATTERN = re.compile('(记住|保存|记录|沉淀|长期记忆|持久记忆)')
DURABLE_MEMORY_LINE_PATTERNS = (('project-conventions', re.compile('(?i)^Project convention:\\s*(.+)$')), ('key-decisions', re.compile('(?i)^Decision:\\s*(.+)$')), ('dependency-facts', re.compile('(?i)^Dependency:\\s*(.+)$')), ('user-preferences', re.compile('(?i)^Preference:\\s*(.+)$')), ('project-conventions', re.compile('^项目约定：\\s*(.+)$')), ('key-decisions', re.compile('^决策：\\s*(.+)$')), ('dependency-facts', re.compile('^依赖：\\s*(.+)$')), ('user-preferences', re.compile('^偏好：\\s*(.+)$')))
SECRET_SHAPED_TEXT_PATTERN = re.compile('(?i)(\\b(api[_ -]?key|token|secret|password)\\b|sk-[A-Za-z0-9_-]{6,})')

@dataclass
class PromptPrefix:
    text: str
    hash: str
    workspace_fingerprint: str
    tool_signature: str
    built_at: str

class SessionStore:

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, session_id):
        return self.root / f'{session_id}.json'

    def save(self, session):
        path = self.path(session['id'])
        path.write_text(json.dumps(session, indent=2), encoding='utf-8')
        return path

    def load(self, session_id):
        return json.loads(self.path(session_id).read_text(encoding='utf-8'))

    def latest(self):
        files = sorted(self.root.glob('*.json'), key=lambda path: path.stat().st_mtime)
        return files[-1].stem if files else None

class Meow(AgentStateMixin):

    def __init__(self, model_client, workspace, session_store, session=None, run_store=None, approval_policy='ask', max_steps=6, max_new_tokens=512, depth=0, max_depth=1, read_only=False, shell_env_allowlist=None, secret_env_names=None, feature_flags=None):
        self.model_client = model_client
        self.workspace = workspace
        self.root = Path(workspace.repo_root)
        self.session_store = session_store
        self.approval_policy = approval_policy
        self.max_steps = max_steps
        self.max_new_tokens = max_new_tokens
        self.depth = depth
        self.max_depth = max_depth
        self.read_only = read_only
        self.guardrails = Guardrails(secret_env_names=secret_env_names, shell_env_allowlist=shell_env_allowlist)
        self.shell_env_allowlist = self.guardrails.shell_env_allowlist
        self.secret_env_names = self.guardrails.secret_env_names
        self.feature_flags = dict(DEFAULT_FEATURE_FLAGS)
        if feature_flags:
            self.feature_flags.update({str(key): bool(value) for key, value in feature_flags.items()})
        self.run_store = run_store or RunStore(Path(workspace.repo_root) / '.meow' / 'runs')
        self.session = session or {'id': datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6], 'created_at': now(), 'workspace_root': workspace.repo_root, 'history': [], 'memory': memorylib.default_memory_state()}
        self._ensure_session_shape()
        self.memory = memorylib.LayeredMemory(self.session.setdefault('memory', memorylib.default_memory_state()), workspace_root=self.root)
        self.session['memory'] = self.memory.to_dict()
        self.tools = self.build_tools()
        self.prefix_state = self.build_prefix()
        self.prefix = self.prefix_state.text
        self.context_manager = ContextManager(self)
        self.resume_state = self.evaluate_resume_state()
        self.session_path = self.session_store.save(self.session)
        self.current_task_state = None
        self.current_run_dir = None
        self.last_prompt_metadata = {}
        self.last_completion_metadata = {}
        self.last_durable_promotions = []
        self.last_durable_rejections = []
        self.last_durable_superseded = []
        self._last_tool_result_metadata = {}
        self._last_prefix_refresh = {'workspace_changed': False, 'prefix_changed': False}

    @classmethod
    def from_session(cls, model_client, workspace, session_store, session_id, **kwargs):
        return cls(model_client=model_client, workspace=workspace, session_store=session_store, session=session_store.load(session_id), **kwargs)

    def ask(self, user_message):
        """执行一次完整的 agent 回合，直到产出最终答案或命中停止条件。

        为什么存在：
        `ask()` 是整个 runtime 的总调度器。它把“用户提一个请求”扩展成一条
        可持续推进的控制循环：记录会话、组 prompt、调用模型、执行工具、
        写 trace/report、更新状态，直到模型给出最终答案或系统主动停下。

        输入 / 输出：
        - 输入：`user_message`，即用户这一次的任务描述
        - 输出：字符串形式的最终回答；如果中途达到步数上限或重试上限，
          返回的是一条停止原因说明

        在 agent 链路里的位置：
        它是 CLI 和底层工具/模型之间的核心桥梁。CLI 收到用户输入后基本只做
        一件事：调用 `agent.ask()`。而 `ask()` 内部再去驱动 `ContextManager`
        组 prompt、`model_client.complete()` 调模型、`run_tool()` 执行动作。
        如果新人想理解 meow 是怎么“从一句话跑成一个 agent 流程”的，
        这里就是最关键的入口。
        """
        run_started_at = time.monotonic()
        self.memory.set_task_summary(user_message)
        self.record({'role': 'user', 'content': user_message, 'created_at': now()})
        task_state = TaskState.create(run_id=self.new_run_id(), task_id=self.new_task_id(), user_request=user_message)
        task_state.resume_status = self.resume_state.get('status', CHECKPOINT_NONE_STATUS)
        self.current_task_state = task_state
        self.current_run_dir = self.run_store.start_run(task_state)
        self.emit_trace(task_state, 'run_started', {'task_id': task_state.task_id, 'user_request': clip(user_message, 300)})
        tool_steps = 0
        attempts = 0
        max_attempts = max(self.max_steps * 3, self.max_steps + 4)
        while tool_steps < self.max_steps and attempts < max_attempts:
            attempts += 1
            task_state.record_attempt()
            self.run_store.write_task_state(task_state)
            prompt_started_at = time.monotonic()
            prompt, prompt_metadata = self._build_prompt_and_metadata(user_message)
            self.emit_trace(task_state, 'prompt_built', {'prompt_metadata': prompt_metadata, 'duration_ms': int((time.monotonic() - prompt_started_at) * 1000)})
            if prompt_metadata.get('resume_status') == CHECKPOINT_PARTIAL_STALE_STATUS:
                checkpoint = self.create_checkpoint(task_state, user_message, trigger='freshness_mismatch')
                self.run_store.write_task_state(task_state)
                self.emit_trace(task_state, 'checkpoint_created', {'checkpoint_id': checkpoint['checkpoint_id'], 'trigger': 'freshness_mismatch'})
            elif prompt_metadata.get('resume_status') == CHECKPOINT_WORKSPACE_MISMATCH_STATUS:
                self.emit_trace(task_state, 'runtime_identity_mismatch', {'fields': list(prompt_metadata.get('runtime_identity_mismatch_fields', []))})
                checkpoint = self.create_checkpoint(task_state, user_message, trigger='workspace_mismatch')
                self.run_store.write_task_state(task_state)
                self.emit_trace(task_state, 'checkpoint_created', {'checkpoint_id': checkpoint['checkpoint_id'], 'trigger': 'workspace_mismatch'})
            if prompt_metadata.get('budget_reductions'):
                checkpoint = self.create_checkpoint(task_state, user_message, trigger='context_reduction')
                self.run_store.write_task_state(task_state)
                self.emit_trace(task_state, 'checkpoint_created', {'checkpoint_id': checkpoint['checkpoint_id'], 'trigger': 'context_reduction'})
            self.emit_trace(task_state, 'model_requested', {'attempts': task_state.attempts, 'tool_steps': task_state.tool_steps, 'prompt_cache_key': prompt_metadata.get('prompt_cache_key')})
            prompt_cache_key = None
            prompt_cache_retention = None
            if getattr(self.model_client, 'supports_prompt_cache', False):
                prompt_cache_key = prompt_metadata.get('prompt_cache_key')
                prompt_cache_retention = 'in_memory'
            model_started_at = time.monotonic()
            raw = self.model_client.complete(prompt, self.max_new_tokens, prompt_cache_key=prompt_cache_key, prompt_cache_retention=prompt_cache_retention)
            completion_metadata = dict(getattr(self.model_client, 'last_completion_metadata', {}) or {})
            if completion_metadata:
                prompt_metadata.update(completion_metadata)
            self.last_completion_metadata = completion_metadata
            self.last_prompt_metadata = prompt_metadata
            kind, payload = self.parse(raw)
            self.emit_trace(task_state, 'model_parsed', {'kind': kind, 'completion_metadata': completion_metadata, 'duration_ms': int((time.monotonic() - model_started_at) * 1000)})
            if kind == 'tool':
                tool_steps += 1
                name = payload.get('name', '')
                args = payload.get('args', {})
                task_state.record_tool(name)
                tool_started_at = time.monotonic()
                result = self.run_tool(name, args)
                self.record({'role': 'tool', 'name': name, 'args': args, 'content': result, 'created_at': now()})
                self.run_store.write_task_state(task_state)
                self.emit_trace(task_state, 'tool_executed', {'name': name, 'args': args, 'result': clip(result, 500), 'duration_ms': int((time.monotonic() - tool_started_at) * 1000), **dict(self._last_tool_result_metadata or {})})
                checkpoint = self.create_checkpoint(task_state, user_message, trigger='tool_executed')
                self.run_store.write_task_state(task_state)
                self.emit_trace(task_state, 'checkpoint_created', {'checkpoint_id': checkpoint['checkpoint_id'], 'trigger': 'tool_executed'})
                continue
            if kind == 'retry':
                self.record({'role': 'assistant', 'content': payload, 'created_at': now()})
                self.run_store.write_task_state(task_state)
                continue
            final = (payload or raw).strip()
            self.record({'role': 'assistant', 'content': final, 'created_at': now()})
            task_state.finish_success(final)
            self.promote_durable_memory(user_message, final)
            checkpoint = self.create_checkpoint(task_state, user_message, trigger='run_finished')
            self.run_store.write_task_state(task_state)
            self.emit_trace(task_state, 'checkpoint_created', {'checkpoint_id': checkpoint['checkpoint_id'], 'trigger': 'run_finished'})
            self.emit_trace(task_state, 'run_finished', {'status': task_state.status, 'stop_reason': task_state.stop_reason, 'final_answer': final, 'run_duration_ms': int((time.monotonic() - run_started_at) * 1000)})
            self.run_store.write_report(task_state, self.redact_artifact(self.build_report(task_state)))
            return final
        if attempts >= max_attempts and tool_steps < self.max_steps:
            final = 'Stopped after too many malformed model responses without a valid tool call or final answer.'
            task_state.stop_retry_limit(final)
        else:
            final = 'Stopped after reaching the step limit without a final answer.'
            task_state.stop_step_limit(final)
        self.record({'role': 'assistant', 'content': final, 'created_at': now()})
        self.promote_durable_memory(user_message, final)
        self.run_store.write_task_state(task_state)
        checkpoint = self.create_checkpoint(task_state, user_message, trigger=task_state.stop_reason or 'run_stopped')
        self.emit_trace(task_state, 'checkpoint_created', {'checkpoint_id': checkpoint['checkpoint_id'], 'trigger': task_state.stop_reason or 'run_stopped'})
        self.emit_trace(task_state, 'run_finished', {'status': task_state.status, 'stop_reason': task_state.stop_reason, 'final_answer': final, 'run_duration_ms': int((time.monotonic() - run_started_at) * 1000)})
        self.run_store.write_report(task_state, self.redact_artifact(self.build_report(task_state)))
        return final

    def run_tool(self, name, args):
        """执行一次工具调用，并在执行前后套上完整护栏。

        为什么存在：
        在 agent 系统里，真正危险的不是“模型会不会想调用工具”，而是
        “平台有没有在执行前把边界守住”。这个函数就是工具层的总闸口：
        所有工具调用都必须先经过它，不能让模型直接碰到底层函数。

        输入 / 输出：
        - 输入：工具名 `name`，参数字典 `args`
        - 输出：字符串结果。无论是成功结果还是错误信息，都会统一返回文本，
          这样模型下一轮都能继续消费这份反馈。

        在 agent 链路里的位置：
        它位于 `ask()` 的“模型决定要调用工具”之后，是控制循环里真正把模型
        意图落到外部世界的一步。因此这里串起了几乎所有安全与可控设计：
        工具是否存在、参数是否合法、是否重复、是否需要审批、执行结果是否裁剪、
        是否需要回写记忆。
        """
        tool = self.tools.get(name)
        if tool is None:
            self._last_tool_result_metadata = {'tool_status': 'rejected', 'tool_error_code': 'unknown_tool', 'security_event_type': '', 'risk_level': 'high', 'read_only': False, 'affected_paths': [], 'workspace_changed': False, 'diff_summary': []}
            return f"error: unknown tool '{name}'"
        try:
            self.validate_tool(name, args)
        except Exception as exc:
            example = self.tool_example(name)
            message = f'error: invalid arguments for {name}: {exc}'
            if example:
                message += f'\nexample: {example}'
            security_event_type = 'path_escape' if 'path escapes workspace' in str(exc) else ''
            self._last_tool_result_metadata = {'tool_status': 'rejected', 'tool_error_code': 'invalid_arguments', 'security_event_type': security_event_type, 'risk_level': 'high' if tool['risky'] else 'low', 'read_only': not tool['risky'], 'affected_paths': [], 'workspace_changed': False, 'diff_summary': []}
            return message
        if self.repeated_tool_call(name, args):
            self._last_tool_result_metadata = {'tool_status': 'rejected', 'tool_error_code': 'repeated_identical_call', 'security_event_type': '', 'risk_level': 'high' if tool['risky'] else 'low', 'read_only': not tool['risky'], 'affected_paths': [], 'workspace_changed': False, 'diff_summary': []}
            return f'error: repeated identical tool call for {name}; choose a different tool or return a final answer'
        if name == 'run_shell':
            danger_reason = check_dangerous_command(str(args.get('command', '')))
            if danger_reason:
                self._last_tool_result_metadata = {'tool_status': 'rejected', 'tool_error_code': 'dangerous_command', 'security_event_type': 'dangerous_command', 'risk_level': 'high', 'read_only': False, 'affected_paths': [], 'workspace_changed': False, 'diff_summary': []}
                return f'error: dangerous command blocked by safety guard\nreason: {danger_reason}\ncommand: {str(args.get("command", ""))}\ntip: Use safe file operations (write_file, patch_file) instead of raw shell commands for destructive operations.'
        if tool['risky'] and (not self.approve(name, args)):
            self._last_tool_result_metadata = {'tool_status': 'rejected', 'tool_error_code': 'approval_denied', 'security_event_type': 'read_only_block' if self.read_only else 'approval_denied', 'risk_level': 'high', 'read_only': False, 'affected_paths': [], 'workspace_changed': False, 'diff_summary': []}
            return f'error: approval denied for {name}'
        before_snapshot = self.capture_workspace_snapshot() if tool['risky'] else {}
        after_snapshot = before_snapshot
        try:
            result = clip(tool['run'](args))
            after_snapshot = self.capture_workspace_snapshot() if tool['risky'] else before_snapshot
            affected_paths, diff_summary = self.diff_workspace_snapshots(before_snapshot, after_snapshot)
            workspace_changed = bool(affected_paths)
            tool_status = 'ok'
            tool_error_code = ''
            if name == 'run_shell':
                match = re.search('exit_code:\\s*(-?\\d+)', result)
                exit_code = int(match.group(1)) if match else 0
                if exit_code != 0 and workspace_changed:
                    tool_status = 'partial_success'
                    tool_error_code = 'tool_partial_success'
                elif exit_code != 0:
                    tool_status = 'error'
                    tool_error_code = 'tool_failed'
            self.update_memory_after_tool(name, args, result)
            self._last_tool_result_metadata = {'tool_status': tool_status, 'tool_error_code': tool_error_code, 'security_event_type': '', 'risk_level': 'high' if tool['risky'] else 'low', 'read_only': not tool['risky'], 'affected_paths': affected_paths, 'workspace_changed': workspace_changed, 'workspace_fingerprint': self.workspace.fingerprint(), 'diff_summary': diff_summary}
            self.record_process_note_for_tool(name, self._last_tool_result_metadata)
            return result
        except Exception as exc:
            after_snapshot = self.capture_workspace_snapshot() if tool['risky'] else before_snapshot
            affected_paths, diff_summary = self.diff_workspace_snapshots(before_snapshot, after_snapshot)
            workspace_changed = bool(affected_paths)
            security_event_type = 'path_escape' if 'path escapes workspace' in str(exc) else ''
            self._last_tool_result_metadata = {'tool_status': 'partial_success' if workspace_changed else 'error', 'tool_error_code': 'tool_partial_success' if workspace_changed else 'tool_failed', 'security_event_type': security_event_type, 'risk_level': 'high' if tool['risky'] else 'low', 'read_only': not tool['risky'], 'affected_paths': affected_paths, 'workspace_changed': workspace_changed, 'workspace_fingerprint': self.workspace.fingerprint(), 'diff_summary': diff_summary}
            self.record_process_note_for_tool(name, self._last_tool_result_metadata)
            return f'error: tool {name} failed: {exc}'

    def repeated_tool_call(self, name, args):
        tool_events = [item for item in self.session['history'] if item['role'] == 'tool']
        if len(tool_events) < 2:
            return False
        recent = tool_events[-2:]
        return all((item['name'] == name and item['args'] == args for item in recent))

    @staticmethod
    def new_task_id():
        return 'task_' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]

    @staticmethod
    def new_run_id():
        return 'run_' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]

    def build_report(self, task_state):
        return {'run_id': task_state.run_id, 'task_id': task_state.task_id, 'status': task_state.status, 'stop_reason': task_state.stop_reason, 'final_answer': task_state.final_answer, 'tool_steps': task_state.tool_steps, 'attempts': task_state.attempts, 'checkpoint_id': task_state.checkpoint_id, 'resume_status': task_state.resume_status, 'task_state': task_state.to_dict(), 'prompt_metadata': self.last_prompt_metadata, 'durable_promotions': list(self.last_durable_promotions), 'durable_rejections': list(self.last_durable_rejections), 'durable_superseded': list(self.last_durable_superseded), 'redacted_env': self.detected_secret_env_summary()}

    def tool_example(self, name):
        return toolkit.tool_example(name)

    def validate_tool(self, name, args):
        """把通用工具校验和 runtime 级额外约束串起来。"""
        toolkit.validate_tool(self, name, args)
        if name == 'delegate':
            if self.depth >= self.max_depth:
                raise ValueError('delegate depth exceeded')

    def tool_list_files(self, args):
        return toolkit.tool_list_files(self, args)

    def tool_read_file(self, args):
        return toolkit.tool_read_file(self, args)

    def tool_search(self, args):
        return toolkit.tool_search(self, args)

    def tool_run_shell(self, args):
        return toolkit.tool_run_shell(self, args)

    def tool_write_file(self, args):
        return toolkit.tool_write_file(self, args)

    def tool_patch_file(self, args):
        return toolkit.tool_patch_file(self, args)

    def tool_delegate(self, args):
        return toolkit.tool_delegate(self, args)

    def approve(self, name, args):
        return harness_approve(self.approval_policy, self.read_only, name, args)

    @staticmethod
    def parse(raw):
        """把模型原始输出解析成 runtime 可执行的动作或最终答案。

        为什么存在：
        模型输出首先是自然语言文本，而 runtime 需要的是结构化决策：
        “这是工具调用”还是“这是最终答案”。如果没有这层解析，后面的工具校验、
        审批和执行链路就没法可靠工作。

        输入 / 输出：
        - 输入：模型返回的原始文本 `raw`
        - 输出：`(kind, payload)`，其中 `kind` 可能是 `tool`、`final`、`retry`

        在 agent 链路里的位置：
        它位于 `model_client.complete()` 之后、`run_tool()` 之前，是模型输出
        进入平台控制流的第一道结构化关口。
        """
        raw = str(raw)
        if '<tool>' in raw and ('<final>' not in raw or raw.find('<tool>') < raw.find('<final>')):
            body = Meow.extract(raw, 'tool')
            try:
                payload = json.loads(body)
            except Exception:
                return ('retry', Meow.retry_notice('model returned malformed tool JSON'))
            if not isinstance(payload, dict):
                return ('retry', Meow.retry_notice('tool payload must be a JSON object'))
            if not str(payload.get('name', '')).strip():
                return ('retry', Meow.retry_notice('tool payload is missing a tool name'))
            args = payload.get('args', {})
            if args is None:
                payload['args'] = {}
            elif not isinstance(args, dict):
                return ('retry', Meow.retry_notice())
            return ('tool', payload)
        if '<tool' in raw and ('<final>' not in raw or raw.find('<tool') < raw.find('<final>')):
            payload = Meow.parse_xml_tool(raw)
            if payload is not None:
                return ('tool', payload)
            return ('retry', Meow.retry_notice())
        if '<final>' in raw:
            final = Meow.extract(raw, 'final').strip()
            if final:
                return ('final', final)
            return ('retry', Meow.retry_notice('model returned an empty <final> answer'))
        raw = raw.strip()
        if raw:
            return ('final', raw)
        return ('retry', Meow.retry_notice('model returned an empty response'))

    @staticmethod
    def retry_notice(problem=None):
        prefix = 'Runtime notice'
        if problem:
            prefix += f': {problem}'
        else:
            prefix += ': model returned malformed tool output'
        return f'{prefix}. Reply with a valid <tool> call or a non-empty <final> answer. For multi-line files, prefer <tool name="write_file" path="file.py"><content>...</content></tool>.'

    @staticmethod
    def parse_xml_tool(raw):
        match = re.search('<tool(?P<attrs>[^>]*)>(?P<body>.*?)</tool>', raw, re.S)
        if not match:
            return None
        attrs = Meow.parse_attrs(match.group('attrs'))
        name = str(attrs.pop('name', '')).strip()
        if not name:
            return None
        body = match.group('body')
        args = dict(attrs)
        for key in ('content', 'old_text', 'new_text', 'command', 'task', 'pattern', 'path'):
            if f'<{key}>' in body:
                args[key] = Meow.extract_raw(body, key)
        body_text = body.strip('\n')
        if name == 'write_file' and 'content' not in args and body_text:
            args['content'] = body_text
        if name == 'delegate' and 'task' not in args and body_text:
            args['task'] = body_text.strip()
        return {'name': name, 'args': args}

    @staticmethod
    def parse_attrs(text):
        attrs = {}
        for match in re.finditer('([A-Za-z_][A-Za-z0-9_]*)\\s*=\\s*(?:"([^"]*)"|\'([^\']*)\')', text):
            attrs[match.group(1)] = match.group(2) if match.group(2) is not None else match.group(3)
        return attrs

    @staticmethod
    def extract(text, tag):
        start_tag = f'<{tag}>'
        end_tag = f'</{tag}>'
        start = text.find(start_tag)
        if start == -1:
            return text
        start += len(start_tag)
        end = text.find(end_tag, start)
        if end == -1:
            return text[start:].strip()
        return text[start:end].strip()

    @staticmethod
    def extract_raw(text, tag):
        start_tag = f'<{tag}>'
        end_tag = f'</{tag}>'
        start = text.find(start_tag)
        if start == -1:
            return text
        start += len(start_tag)
        end = text.find(end_tag, start)
        if end == -1:
            return text[start:]
        return text[start:end]

    def reset(self):
        self.session['history'] = []
        self.session['memory'].clear()
        self.session['memory'].update(memorylib.default_memory_state())
        self.memory = memorylib.LayeredMemory(self.session['memory'], workspace_root=self.root)
        self.session_store.save(self.session)

    def path(self, raw_path):
        path = Path(raw_path)
        path = path if path.is_absolute() else self.root / path
        resolved = path.resolve()
        if os.path.commonpath([str(self.root), str(resolved)]) != str(self.root):
            raise ValueError(f'path escapes workspace: {raw_path}')
        return resolved
