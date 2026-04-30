"""Agent 运行时核心逻辑。

Pico 就是包在模型外面的控制循环：负责组 prompt、解析模型输出、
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
from .. import tools as toolkit
from ..harness import Guardrails, approve as harness_approve, SECRET_SHAPED_TEXT_PATTERN, REDACTED_VALUE, emit as harness_emit
from ..sensors.workspace import IGNORED_PATH_NAMES, MAX_HISTORY, WorkspaceContext, now
from ..sensors.hashing import file_freshness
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

class AgentStateMixin:

    def _ensure_session_shape(self):
        self.session.setdefault('history', [])
        self.session.setdefault('memory', memorylib.default_memory_state())
        checkpoints = self.session.setdefault('checkpoints', {})
        if not isinstance(checkpoints, dict):
            checkpoints = {}
            self.session['checkpoints'] = checkpoints
        checkpoints.setdefault('current_id', '')
        checkpoints.setdefault('items', {})
        runtime_identity = self.session.setdefault('runtime_identity', {})
        if not isinstance(runtime_identity, dict):
            self.session['runtime_identity'] = {}
        resume_state = self.session.setdefault('resume_state', {})
        if not isinstance(resume_state, dict):
            self.session['resume_state'] = {}

    def current_runtime_identity(self):
        return {'session_id': self.session.get('id', ''), 'cwd': str(self.root), 'model': str(getattr(self.model_client, 'model', '')), 'model_client': self.model_client.__class__.__name__, 'approval_policy': self.approval_policy, 'read_only': bool(self.read_only), 'max_steps': int(self.max_steps), 'max_new_tokens': int(self.max_new_tokens), 'feature_flags': dict(self.feature_flags), 'shell_env_allowlist': list(self.shell_env_allowlist), 'workspace_fingerprint': getattr(getattr(self, 'prefix_state', None), 'workspace_fingerprint', self.workspace.fingerprint()), 'tool_signature': self.tool_signature()}

    def checkpoint_state(self):
        self._ensure_session_shape()
        return self.session['checkpoints']

    def current_checkpoint(self):
        state = self.checkpoint_state()
        checkpoint_id = str(state.get('current_id', '')).strip()
        if not checkpoint_id:
            return None
        return state.get('items', {}).get(checkpoint_id)

    def invalidate_stale_memory(self):
        invalidated = self.memory.invalidate_stale_file_summaries()
        self.session['memory'] = self.memory.to_dict()
        return invalidated

    def evaluate_resume_state(self):
        previous_resume_state = dict(self.session.get('resume_state', {}) or {})
        invalidated = self.invalidate_stale_memory()
        checkpoint = self.current_checkpoint()
        status = CHECKPOINT_NONE_STATUS
        stale_paths = list(invalidated)
        mismatch_fields = []
        if checkpoint:
            if checkpoint.get('schema_version') != CHECKPOINT_SCHEMA_VERSION:
                status = CHECKPOINT_SCHEMA_MISMATCH_STATUS
            else:
                for item in checkpoint.get('key_files', []):
                    path = str(item.get('path', '')).strip()
                    if not path:
                        continue
                    expected = item.get('freshness')
                    current = file_freshness(path, self.root)
                    if expected != current and path not in stale_paths:
                        stale_paths.append(path)
                saved_identity = dict(checkpoint.get('runtime_identity', {}) or self.session.get('runtime_identity', {}) or {})
                current_identity = self.current_runtime_identity()
                identity_keys = ('cwd', 'model', 'model_client', 'approval_policy', 'read_only', 'max_steps', 'max_new_tokens', 'feature_flags', 'shell_env_allowlist', 'workspace_fingerprint', 'tool_signature')
                for key in identity_keys:
                    if key not in saved_identity:
                        continue
                    if saved_identity.get(key) != current_identity.get(key):
                        mismatch_fields.append(key)
                mismatch_fields.sort()
                if stale_paths:
                    status = CHECKPOINT_PARTIAL_STALE_STATUS
                elif mismatch_fields:
                    status = CHECKPOINT_WORKSPACE_MISMATCH_STATUS
                else:
                    status = CHECKPOINT_FULL_VALID_STATUS
        resume_state = {'status': status, 'stale_paths': stale_paths, 'runtime_identity_mismatch_fields': mismatch_fields, 'stale_summary_invalidations': max(len(invalidated), int(previous_resume_state.get('stale_summary_invalidations', 0)) if status == CHECKPOINT_PARTIAL_STALE_STATUS else 0)}
        self.session['resume_state'] = resume_state
        self.session['runtime_identity'] = self.current_runtime_identity()
        return resume_state

    def render_checkpoint_text(self):
        checkpoint = self.current_checkpoint()
        if not checkpoint:
            return ''
        lines = ['Task checkpoint:', f"- Resume status: {self.resume_state.get('status', CHECKPOINT_NONE_STATUS)}", f"- Current goal: {checkpoint.get('current_goal', '-') or '-'}", f"- Current blocker: {checkpoint.get('current_blocker', '-') or '-'}", f"- Next step: {checkpoint.get('next_step', '-') or '-'}"]
        key_files = [str(item.get('path', '')).strip() for item in checkpoint.get('key_files', []) if str(item.get('path', '')).strip()]
        lines.append(f"- Key files: {', '.join(key_files) or '-'}")
        if checkpoint.get('completed'):
            lines.append('- Completed: ' + ' | '.join((str(item) for item in checkpoint.get('completed', []))))
        if checkpoint.get('excluded'):
            lines.append('- Excluded: ' + ' | '.join((str(item) for item in checkpoint.get('excluded', []))))
        if self.resume_state.get('stale_paths'):
            lines.append('- Stale paths: ' + ', '.join(self.resume_state['stale_paths']))
        summary = str(checkpoint.get('summary', '')).strip()
        if summary:
            lines.append(f'- Summary: {summary}')
        return '\n'.join(lines)

    @staticmethod
    def remember(bucket, item, limit):
        if not item:
            return
        if item in bucket:
            bucket.remove(item)
        bucket.append(item)
        del bucket[:-limit]

    def build_tools(self):
        return toolkit.build_tool_registry(self)

    def tool_signature(self):
        payload = []
        for name in sorted(self.tools):
            tool = self.tools[name]
            payload.append({'name': name, 'schema': tool['schema'], 'risky': tool['risky'], 'description': tool['description']})
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode('utf-8')).hexdigest()

    def build_prefix(self):
        tool_lines = []
        for name, tool in self.tools.items():
            fields = ', '.join((f'{key}: {value}' for key, value in tool['schema'].items()))
            risk = 'approval required' if tool['risky'] else 'safe'
            tool_lines.append(f"- {name}({fields}) [{risk}] {tool['description']}")
        tool_text = '\n'.join(tool_lines)
        examples = '\n'.join(['<tool>{"name":"list_files","args":{"path":"."}}</tool>', '<tool>{"name":"read_file","args":{"path":"README.md","start":1,"end":80}}</tool>', '<tool name="write_file" path="binary_search.py"><content>def binary_search(nums, target):\n    return -1\n</content></tool>', '<tool name="patch_file" path="binary_search.py"><old_text>return -1</old_text><new_text>return mid</new_text></tool>', '<tool>{"name":"run_shell","args":{"command":"uv run --with pytest python -m pytest -q","timeout":20}}</tool>', '<final>Done.</final>'])
        text = textwrap.dedent(f'            You are pico, a small local coding agent working inside a local repository.\n\n            Rules:\n            - Use tools instead of guessing about the workspace.\n            - Return exactly one <tool>...</tool> or one <final>...</final>.\n            - Tool calls must look like:\n              <tool>{{"name":"tool_name","args":{{...}}}}</tool>\n            - For write_file and patch_file with multi-line text, prefer XML style:\n              <tool name="write_file" path="file.py"><content>...</content></tool>\n            - Final answers must look like:\n              <final>your answer</final>\n            - Never invent tool results.\n            - Keep answers concise and concrete.\n            - If the user asks you to create or update a specific file and the path is clear, use write_file or patch_file instead of repeatedly listing files.\n            - Before writing tests for existing code, read the implementation first.\n            - When writing tests, match the current implementation unless the user explicitly asked you to change the code.\n            - New files should be complete and runnable, including obvious imports.\n            - Do not repeat the same tool call with the same arguments if it did not help. Choose a different tool or return a final answer.\n            - Required tool arguments must not be empty. Do not call read_file, write_file, patch_file, run_shell, or delegate with args={{}}.\n\n            Tools:\n            {tool_text}\n\n            Valid response examples:\n            {examples}\n\n            {self.workspace.text()}\n            ').strip()
        return PromptPrefix(text=text, hash=hashlib.sha256(text.encode('utf-8')).hexdigest(), workspace_fingerprint=self.workspace.fingerprint(), tool_signature=self.tool_signature(), built_at=now())

    def _apply_prefix_state(self, prefix_state):
        self.prefix_state = prefix_state
        self.prefix = prefix_state.text

    def refresh_prefix(self, force=False):
        previous_hash = getattr(getattr(self, 'prefix_state', None), 'hash', None)
        previous_workspace_fingerprint = getattr(getattr(self, 'prefix_state', None), 'workspace_fingerprint', None)
        refreshed_workspace = WorkspaceContext.build(self.root)
        refreshed_workspace_fingerprint = refreshed_workspace.fingerprint()
        workspace_changed = force or refreshed_workspace_fingerprint != previous_workspace_fingerprint
        if workspace_changed:
            self.workspace = refreshed_workspace
        prefix_state = self.build_prefix() if workspace_changed or force or previous_hash is None else self.prefix_state
        prefix_changed = force or previous_hash != prefix_state.hash
        if prefix_changed:
            self._apply_prefix_state(prefix_state)
        self._last_prefix_refresh = {'workspace_changed': workspace_changed, 'prefix_changed': prefix_changed}
        return dict(self._last_prefix_refresh)

    def memory_text(self):
        return self.memory.render_memory_text()

    def history_text(self):
        history = self.session['history']
        if not history:
            return '- empty'
        lines = []
        seen_reads = set()
        recent_start = max(0, len(history) - 6)
        for index, item in enumerate(history):
            recent = index >= recent_start
            if item['role'] == 'tool' and item['name'] == 'read_file' and (not recent):
                path = str(item['args'].get('path', ''))
                if path in seen_reads:
                    continue
                seen_reads.add(path)
            if item['role'] == 'tool':
                limit = 900 if recent else 180
                lines.append(f"[tool:{item['name']}] {json.dumps(item['args'], sort_keys=True)}")
                lines.append(clip(item['content'], limit))
            else:
                limit = 900 if recent else 220
                lines.append(f"[{item['role']}] {clip(item['content'], limit)}")
        return clip('\n'.join(lines), MAX_HISTORY)

    def feature_enabled(self, name):
        return bool(self.feature_flags.get(str(name), False))

    def prompt(self, user_message):
        prompt, _ = self._build_prompt_and_metadata(user_message)
        return prompt

    def record(self, item):
        self.session['history'].append(item)
        self.session_path = self.session_store.save(self.session)

    def is_secret_env_name(self, name):
        return self.guardrails.is_secret_env_name(name)

    def detected_secret_env_summary(self):
        return self.guardrails.detected_secret_env_summary()

    def redact_text(self, text):
        return self.guardrails.redact_text(text)

    def redact_artifact(self, value, key=None):
        return self.guardrails.redact_artifact(value, key=key)

    def shell_env(self):
        return self.guardrails.shell_env(self.root)

    def prompt_metadata(self, user_message, prompt):
        _, metadata = self._build_prompt_and_metadata(user_message)
        return metadata

    def _build_prompt_and_metadata(self, user_message):
        refresh = self.refresh_prefix()
        self.resume_state = self.evaluate_resume_state()
        prompt, metadata = self.context_manager.build(user_message)
        metadata.update({'prefix_chars': len(self.prefix), 'workspace_chars': len(self.workspace.text()), 'memory_chars': len(self.memory_text()), 'history_chars': len(self.history_text()), 'request_chars': len(user_message), 'tool_count': len(self.tools), 'workspace_docs': len(self.workspace.project_docs), 'recent_commits': len(self.workspace.recent_commits), 'prefix_hash': self.prefix_state.hash, 'prompt_cache_key': self.prefix_state.hash, 'workspace_fingerprint': self.prefix_state.workspace_fingerprint, 'tool_signature': self.prefix_state.tool_signature, 'workspace_changed': refresh['workspace_changed'], 'prefix_changed': refresh['prefix_changed'], 'prompt_cache_supported': bool(getattr(self.model_client, 'supports_prompt_cache', False)), 'resume_status': self.resume_state.get('status', CHECKPOINT_NONE_STATUS), 'stale_summary_invalidations': int(self.resume_state.get('stale_summary_invalidations', 0)), 'stale_paths': list(self.resume_state.get('stale_paths', [])), 'runtime_identity_mismatch_fields': list(self.resume_state.get('runtime_identity_mismatch_fields', []))})
        metadata.update(self.detected_secret_env_summary())
        return (prompt, metadata)

    def emit_trace(self, task_state, event, payload=None):
        payload = self.redact_artifact(payload or {})
        payload['event'] = event
        payload['created_at'] = now()
        self.run_store.append_trace(task_state, payload)
        harness_emit(event, agent=self, task_state=task_state, payload=payload)
        return payload

    def capture_workspace_snapshot(self):
        snapshot = {}
        for path in self.root.rglob('*'):
            try:
                relative_parts = path.relative_to(self.root).parts
            except ValueError:
                continue
            if any((part in IGNORED_PATH_NAMES for part in relative_parts)):
                continue
            if not path.is_file():
                continue
            try:
                snapshot[path.relative_to(self.root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
            except Exception:
                continue
        return snapshot

    @staticmethod
    def diff_workspace_snapshots(before, after):
        changed_paths = []
        summaries = []
        all_paths = sorted(set(before) | set(after))
        for path in all_paths:
            if before.get(path) == after.get(path):
                continue
            changed_paths.append(path)
            if path not in before:
                summaries.append(f'created:{path}')
            elif path not in after:
                summaries.append(f'deleted:{path}')
            else:
                summaries.append(f'modified:{path}')
        return (changed_paths, summaries)

    def create_checkpoint(self, task_state, user_message, trigger):
        state = self.checkpoint_state()
        current = self.current_checkpoint()
        checkpoint_id = 'ckpt_' + uuid.uuid4().hex[:8]
        key_files = []
        freshness = {}
        for path in self.memory.to_dict()['working']['recent_files']:
            freshness_val = file_freshness(path, self.root)
            freshness[path] = freshness_val
            key_files.append({'path': path, 'freshness': freshness_val})
        checkpoint = {'checkpoint_id': checkpoint_id, 'parent_checkpoint_id': current.get('checkpoint_id', '') if current else '', 'schema_version': CHECKPOINT_SCHEMA_VERSION, 'created_at': now(), 'current_goal': str(user_message), 'completed': [task_state.final_answer] if task_state.final_answer else [], 'excluded': [], 'current_blocker': '' if str(task_state.stop_reason or '') in ('', 'final_answer_returned') else str(task_state.stop_reason), 'next_step': self.infer_next_step(task_state), 'key_files': key_files, 'freshness': freshness, 'summary': f'{trigger}: {clip(str(user_message), 120)}', 'runtime_identity': self.current_runtime_identity()}
        state['items'][checkpoint_id] = checkpoint
        state['current_id'] = checkpoint_id
        task_state.checkpoint_id = checkpoint_id
        self.session['runtime_identity'] = checkpoint['runtime_identity']
        self.session_path = self.session_store.save(self.session)
        return checkpoint

    def infer_next_step(self, task_state):
        if task_state.status == 'completed':
            return 'No next step recorded.'
        if task_state.stop_reason == 'step_limit_reached':
            return 'Resume from the latest checkpoint and continue the task.'
        if task_state.last_tool:
            return f'Decide the next action after {task_state.last_tool}.'
        return 'Continue the task from the latest checkpoint.'

    def update_memory_after_tool(self, name, args, result):
        """把少量高价值工具结果沉淀到 working memory。

        为什么存在：
        并不是每个工具结果都值得长期带进下一轮 prompt。完整结果已经进了
        `history`，这里只挑少量“下一轮大概率还会用到”的事实做提纯，
        例如最近读写过哪些文件、某个文件读出来的短摘要。

        输入 / 输出：
        - 输入：工具名 `name`、参数 `args`、执行结果 `result`
        - 输出：无显式返回值，副作用是更新 `self.memory`

        在 agent 链路里的位置：
        它发生在 `run_tool()` 真正执行完工具之后、下一轮 prompt 组装之前。
        也就是说：工具结果先进入完整历史，再由这个函数择优沉淀成轻量记忆。
        """
        if not self.feature_enabled('memory'):
            return
        path = args.get('path')
        if not path:
            return
        canonical_path = self.memory.canonical_path(path)
        if name in {'read_file', 'write_file', 'patch_file'}:
            self.memory.remember_file(canonical_path)
        if name == 'read_file':
            summary = memorylib.summarize_read_result(result)
            self.memory.set_file_summary(canonical_path, summary)
            self.memory.append_note(summary, tags=(canonical_path,), source=canonical_path)
        elif name in {'write_file', 'patch_file'}:
            self.memory.invalidate_file_summary(canonical_path)

    def note_tool(self, name, args, result):
        self.update_memory_after_tool(name, args, result)

    def record_process_note_for_tool(self, name, metadata):
        status = str(metadata.get('tool_status', '')).strip()
        if status not in {'partial_success', 'error', 'rejected'}:
            return
        affected_paths = [str(path).strip() for path in metadata.get('affected_paths', []) if str(path).strip()]
        path_text = ', '.join(affected_paths) or 'workspace'
        if status == 'partial_success':
            text = f'{name} partial_success on {path_text}; inspect diff before retry'
        elif status == 'error':
            text = f'{name} error on {path_text}; check the failure before retry'
        else:
            text = f'{name} rejected; choose a different action before retry'
        tags = ['process', status, *affected_paths]
        self.memory.append_note(text, tags=tuple(tags), source=name, kind='process')
        self.session['memory'] = self.memory.to_dict()

    def reject_durable_reason(self, note_text):
        text = str(note_text or '').strip()
        lowered = text.lower()
        if not text:
            return 'empty'
        if REDACTED_VALUE in text or SECRET_SHAPED_TEXT_PATTERN.search(text):
            return 'secret_shaped'
        checkpoint_like_prefixes = ('current goal', 'current blocker', 'next step', 'current phase', 'key files', 'freshness', '当前目标', '当前卡点', '下一步', '当前阶段', '关键文件', '已完成', '已排除')
        if any((lowered.startswith(prefix) for prefix in checkpoint_like_prefixes)):
            return 'transient_task_state'
        if re.search('(?i)\\b(stdout|stderr|traceback|exit_code)\\b', text) or len(text) > 220:
            return 'noisy_output'
        return ''

    def extract_durable_promotions(self, user_message, final_answer):
        user_text = str(user_message or '')
        if not (DURABLE_MEMORY_INTENT_PATTERN.search(user_text) or DURABLE_MEMORY_INTENT_ZH_PATTERN.search(user_text)):
            return ([], [])
        promotions = []
        rejections = []
        for line in str(final_answer or '').splitlines():
            text = line.strip()
            if not text or REDACTED_VALUE in text:
                continue
            for topic, pattern in DURABLE_MEMORY_LINE_PATTERNS:
                match = pattern.match(text)
                if not match:
                    continue
                note_text = match.group(1).strip()
                if note_text:
                    reason = self.reject_durable_reason(note_text)
                    if reason:
                        rejections.append(f'{topic}:{reason}')
                        break
                    promotions.append((topic, note_text))
                break
        return (promotions, rejections)

    def promote_durable_memory(self, user_message, final_answer):
        promotions, rejections = self.extract_durable_promotions(user_message, final_answer)
        promoted, superseded = self.memory.promote_durable(promotions)
        self.session['memory'] = self.memory.to_dict()
        self.last_durable_promotions = promoted
        self.last_durable_rejections = rejections
        self.last_durable_superseded = superseded
        return (promoted, rejections, superseded)