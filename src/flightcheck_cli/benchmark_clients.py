"""Benchmark provider transports and strict native response decoding.

The controller owns fixture writes, tool dispatch, and review policy. A provider
sees a checkout for inspection and returns a patch or a structured decision.
Synthetic connections supply native-shaped records through these same decoders.
"""

import hashlib
import json
import math
import os
import re
import selectors
import shutil
import stat
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path

from .benchmark_quota import reset_epoch


class AdmissionExpired(ValueError):
    """A native model turn was stopped before submission."""


class ClientError(ValueError):
    """The adapter could not establish the frozen role or finish a safe turn."""


class ClaudeReplyError(ClientError):
    """A rejected native reply and the original response to retain."""

    def __init__(self, reason, native_response):
        super().__init__(reason)
        self.native_response = native_response


class NativeTurnTimeout(ClientError):
    """A launched native process ran out of time."""


NATIVE_PROVIDER = {"codex": "openai", "claude": "anthropic"}
PROVIDERS = set(NATIVE_PROVIDER)
PHASES = {"worker", "reviewer", "audit"}
CLAUDE_READ_TOOLS = ("Read", "Glob", "Grep")
CLAUDE_OUTPUT_TOOL = "StructuredOutput"
CLAUDE_AGENT_PROMPTS = {
    "worker": "Inspect the assigned candidate and return only the requested patch or controller tool request.",
    "reviewer": "Review the assigned candidate and return a verdict with findings or a controller tool request.",
    "audit": "Independently review the assigned final candidate and return only the requested audit findings.",
}
SAFE_ENV = {
    "HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR",
    "SYSTEMROOT", "CODEX_HOME", "CLAUDE_CONFIG_DIR",
}
DEFAULT_MODEL_NAMES = {
    "codex": {"GPT 6.2 Sol": "gpt-6.2-sol"},
    "claude": {"Opus 5": "claude-opus-5"},
}
MAX_FRAME_BYTES = 4 * 1024 * 1024
MAX_NATIVE_EVENTS = 8192
MAX_PROJECT_INSTRUCTIONS = 32 * 1024
FLIGHTCHECK_REFERENCE = re.compile(r"flight[\s-]*check", re.IGNORECASE)


def user_environment(*, claude=False):
    """Preserve native login settings and scope process auth to its provider."""
    allowed = SAFE_ENV
    if claude:
        allowed = allowed | {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"}
    env = {name: value for name, value in os.environ.items() if name in allowed}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


def model_id(provider, harness):
    observed = harness.get("native_observation") or {}
    name = harness.get("model_id") or observed.get("model_id") or harness.get("model")
    if not isinstance(name, str):
        raise ClientError("Select a model name that resolves to an exact provider model.")
    resolved = DEFAULT_MODEL_NAMES[provider].get(name, name)
    if not isinstance(resolved, str) or not re.fullmatch(r"[a-z0-9]+[a-z0-9._-]*", resolved):
        raise ClientError("Select a model name that resolves to an exact provider model.")
    if resolved in {"default", "auto", "best", "opus", "sonnet", "haiku"}:
        raise ClientError("Resolve the model alias to an exact client model before launch.")
    return resolved


def _json(text):
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_FRAME_BYTES:
        raise ClientError("Provider returned a missing or oversized JSON result.")

    def unique(fields):
        value = dict(fields)
        if len(value) != len(fields):
            raise ClientError("Provider returned duplicate JSON fields.")
        return value

    try:
        return json.loads(text, object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError):
        raise ClientError("Provider returned malformed JSON.") from None


def _frames(stdout):
    lines = stdout.splitlines()
    if len(lines) > MAX_NATIVE_EVENTS:
        raise ClientError("Provider emitted too many records.")
    for line in lines:
        if line.strip():
            value = _json(line)
            if not isinstance(value, dict):
                raise ClientError("Provider emitted an invalid record.")
            yield value


def _result(role, raw):
    if not isinstance(raw, Mapping):
        raise ClientError("Provider result must be a JSON object.")
    answer = {}
    if raw.get("tools") is not None:
        tools = raw["tools"]
        if not isinstance(tools, list) or not tools or len(tools) > 100:
            raise ClientError("Provider returned an invalid tool dispatch list.")
        for tool in tools:
            if not isinstance(tool, Mapping) or not isinstance(tool.get("argv"), list) or not tool["argv"]:
                raise ClientError("Provider tool dispatch must identify an argument vector.")
            if not all(isinstance(part, str) and part and "\x00" not in part for part in tool["argv"]):
                raise ClientError("Provider tool dispatch arguments must be nonempty text.")
        answer["tools"] = [{"argv": tool["argv"]} for tool in tools]
        if "continuation" in raw:
            if not isinstance(raw["continuation"], str):
                raise ClientError("Provider supplied invalid continuation.")
            answer["continuation"] = raw["continuation"]
        return answer
    if role == "worker":
        return {"patch": raw.get("patch")}
    findings = raw.get("findings")
    if not isinstance(findings, list) or not all(isinstance(item, str) and item.strip() for item in findings):
        raise ClientError("Reviewer reply must contain a findings list.")
    answer["findings"] = findings
    if role == "reviewer":
        if raw.get("verdict") not in ("APPROVE", "REVISE"):
            raise ClientError("Reviewer reply must contain APPROVE or REVISE.")
        answer["verdict"] = raw["verdict"]
    return answer


def _nonnegative(value):
    return value if type(value) is int and value >= 0 else None


def _usage(provider, native):
    native = native if isinstance(native, dict) else {}
    if provider == "codex":
        input_tokens = _nonnegative(native.get("inputTokens"))
        cached = _nonnegative(native.get("cachedInputTokens"))
        output = _nonnegative(native.get("outputTokens"))
        cache_write = _nonnegative(native.get("cacheWriteInputTokens"))
        total = _nonnegative(native.get("totalTokens"))
        if total is None and input_tokens is not None and output is not None:
            total = input_tokens + output
        known_cache = None if cached is None or cache_write is None else cached + cache_write
        input_uncached = (input_tokens - known_cache
                          if input_tokens is not None and known_cache is not None and input_tokens >= known_cache
                          else None)
    else:
        input_uncached = _nonnegative(native.get("input_tokens"))
        cached = _nonnegative(native.get("cache_read_input_tokens"))
        cache_write = _nonnegative(native.get("cache_creation_input_tokens"))
        output = _nonnegative(native.get("output_tokens"))
        counters = (input_uncached, cached, cache_write, output)
        total = sum(counters) if all(value is not None for value in counters) else None
    return {"input_tokens": input_uncached, "cached_input_tokens": cached,
            "cache_write_tokens": cache_write, "output_tokens": output, "tokens": total,
            "source": ("codex.thread/tokenUsage/updated" if provider == "codex" else "claude.result.usage") if native else None}


def _codex_frames(events, *, session=None):
    settings = {}
    text = None
    usage = None
    quota = None
    terminal = None
    error = {}
    for event in events:
        method = event.get("method")
        params = event.get("params") or {}
        if event.get("id") == 10:
            effective = event.get("result") or {}
            settings = {"model": effective.get("model"), "effort": effective.get("reasoningEffort"),
                        "workflow": effective.get("workflow"), "provider": effective.get("modelProvider"),
                        "treatment": effective.get("treatment"),
                        "native_agent": effective.get("native_agent"),
                        "instruction_sources": effective.get("instructionSources")}
            session = (effective.get("thread") or {}).get("id")
        elif params.get("threadId") not in (None, session):
            continue
        elif method == "model/rerouted":
            raise ClientError("Codex rerouted the turn to a different model.")
        elif method == "item/completed":
            item = params.get("item") or {}
            if item.get("type") == "agentMessage" and item.get("phase") in {None, "final_answer"}:
                text = item.get("text")
        elif method == "thread/tokenUsage/updated":
            observed = params.get("tokenUsage")
            if isinstance(observed, Mapping):
                usage = observed.get("last")
        elif method == "account/rateLimits/updated":
            observed = params.get("rateLimits")
            if isinstance(observed, Mapping) and observed.get("rateLimitReachedType") == "rate_limit_reached":
                quota = _codex_quota_fields(observed)
        elif method == "turn/completed":
            turn = params.get("turn") or {}
            terminal = turn.get("status")
            error = turn.get("error") or {}
    code = error.get("codexErrorInfo")
    if terminal == "failed" and code in ("usageLimitExceeded", "rateLimitExceeded"):
        quota = quota or _quota_fields({})
        message = error.get("message")
        if isinstance(message, str) and message.strip():
            quota["reason"] = message
        return None, settings, session, usage, {**quota, "code": code}
    if terminal != "completed":
        raise ClientError("Codex did not complete its native turn.")
    return text, settings, session, usage, None


def _schema_object(**properties):
    return {"type": "object", "additionalProperties": False,
            "properties": properties, "required": list(properties)}


def _claude_schema(role):
    text = {"type": "string"}
    findings = {"type": "array", "items": text}
    argv = {"type": "array", "items": text, "minItems": 1}
    tools = _schema_object(tools={"type": "array", "items": _schema_object(argv=argv), "minItems": 1})
    if role == "worker":
        return _schema_object(reply={"anyOf": [_schema_object(patch=text), tools]})
    if role == "reviewer":
        review = _schema_object(verdict={"enum": ["APPROVE", "REVISE"]}, findings=findings)
        return _schema_object(reply={"anyOf": [review, tools]})
    return _schema_object(reply=_schema_object(findings=findings))


def _claude_schema_argument(role):
    return json.dumps(_claude_schema(role), sort_keys=True, separators=(",", ":"))


def _claude_native_events(stdout, role):
    if not isinstance(stdout, str) or len(stdout.encode()) > MAX_FRAME_BYTES:
        raise ClientError(f"Claude {role} native reply exceeded the output limit or was unavailable.")
    events = list(_frames(stdout))
    for event in events:
        if event.get("type") == "system" and event.get("subtype") == "init":
            tools = event.get("tools")
            if not isinstance(tools, list) or any(
                    tool not in (*CLAUDE_READ_TOOLS, CLAUDE_OUTPUT_TOOL, "EndConversation") for tool in tools):
                raise ClientError("Claude Code advertised tools outside the read-only harness.")
    return events


def _claude_payload(role, native_result):
    value = native_result.get("structured_output")
    subject = f"Claude {role} structured_output"
    if "structured_output" not in native_result:
        raise ClientError(f"{subject} is missing from the native result.")
    if not isinstance(value, dict) or set(value) != {"reply"} or not isinstance(value["reply"], dict):
        raise ClientError(f"{subject} must be an object containing only the reply object.")
    payload = value["reply"]
    fields = {
        "worker": {"patch"}, "reviewer": {"verdict", "findings"}, "audit": {"findings"},
    }[role]
    if role != "audit" and set(payload) == {"tools"}:
        tools = payload["tools"]
        if not isinstance(tools, list) or not tools or any(
                not isinstance(tool, dict) or set(tool) != {"argv"} for tool in tools):
            raise ClientError(f"{subject}.reply.tools must be a nonempty array of argv objects.")
    elif set(payload) != fields:
        expected = ", ".join(sorted(fields))
        if role != "audit":
            expected += " or tools"
        raise ClientError(f"{subject}.reply must contain only {expected}.")
    elif role == "worker" and not isinstance(payload["patch"], str):
        raise ClientError(f"{subject}.reply.patch must be a string.")
    try:
        return _result(role, payload)
    except ClientError as exc:
        raise ClientError(f"{subject}.reply: {exc}") from exc


def _claude_frames(events, role):
    settings = {}
    session = None
    quota = None
    final = None
    assistant_model = None
    for event in events:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            settings = {"model": event.get("model"), "effort": event.get("effort"),
                        "workflow": event.get("workflow"), "treatment": event.get("treatment"),
                        "provider": NATIVE_PROVIDER["claude"], "native_agent": event.get("native_agent")}
            session = event.get("session_id")
        elif kind == "assistant":
            message = event.get("message")
            if not isinstance(message, Mapping):
                raise ClientError("Claude emitted invalid assistant metadata.")
            model = message.get("model")
            if model == "<synthetic>":
                # Claude displays an allowance error as an assistant-shaped
                # frame after the native rejection. It is not a model turn.
                if (quota is not None and session is not None and event.get("session_id") == session
                        and event.get("is_api_error_message") is True and event.get("error") == "rate_limit"):
                    continue
                raise ClientError("Claude emitted a synthetic assistant frame without a matching quota rejection.")
            if model:
                if assistant_model is not None and model != assistant_model:
                    raise ClientError("Claude changed model during the session.")
                assistant_model = model
        elif kind == "rate_limit_event":
            info = event.get("rate_limit_info")
            if not isinstance(info, Mapping):
                raise ClientError("Claude emitted invalid quota metadata.")
            if info.get("status") == "rejected":
                if event.get("session_id") not in (None, session):
                    raise ClientError("Claude emitted a quota rejection for a different session.")
                quota = _quota_fields(info)
        elif kind == "result":
            final = event
    if assistant_model is not None and assistant_model != settings.get("model"):
        raise ClientError("Claude served a model different from the initialized session.")
    if quota is not None:
        counters = (final.get("usage") if final is not None and session
                    and final.get("session_id") == session and final.get("is_error") is True else None)
        return None, settings, session, counters, quota
    if final is None:
        raise ClientError(f"Claude {role} structured reply has no native result record.")
    if final.get("is_error") is not False or final.get("subtype") != "success":
        subtype = final.get("subtype") or "unknown"
        detail = final.get("errors") or final.get("result")
        message = f"Claude {role} structured reply rejected by the provider ({subtype})."
        if detail:
            display = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
            message += " " + display
        raise ClientError(message)
    if final.get("session_id") not in (None, session):
        raise ClientError("Claude emitted a result for a different session.")
    return _claude_payload(role, final), settings, session, final.get("usage"), None


def verify_claude_reply(role, response):
    """Check that a retained native Claude result proves the recorded role reply."""
    native = response.get("native_response")
    expected_digest = hashlib.sha256(_claude_schema_argument(role).encode()).hexdigest()
    if (not isinstance(native, dict) or native.get("schema_sha256") != expected_digest
            or type(native.get("exit_code")) is not int or not isinstance(native.get("stderr"), str)):
        raise ClientError(f"Claude {role} requires the original native response and frozen schema digest.")
    events = _claude_native_events(native.get("stdout"), role)
    payload, settings, session, counters, quota = _claude_frames(events, role)
    effective = response["effective"]
    if (session != response["session"] or settings.get("model") != effective["model"]
            or settings.get("effort") not in (None, effective["effort"])):
        raise ClientError(f"Claude {role} original response does not match the recorded session or harness.")
    if quota is None and native["exit_code"] != 0:
        raise ClientError(f"Claude {role} original native response exited unsuccessfully.")
    usage = response.get("usage")
    if isinstance(usage, dict) and usage.get("tokens") is not None and usage != _usage("claude", counters):
        raise ClientError(f"Claude {role} recorded usage differs from the original native counter.")
    if quota is not None:
        expected = {"quota": quota, "continuation": session}
    else:
        expected = payload
        if "tools" in expected:
            expected["continuation"] = session
    if expected != {key: value for key, value in response.items()
                    if key not in {"effective", "session", "usage", "native_response"}}:
        raise ClientError(f"Claude {role} original structured reply differs from the recorded response.")


def _quota_fields(observed):
    result = {"reason": "Provider reported an allowance stop."}
    observations = {}
    for key in ("primary", "secondary"):
        value = observed.get(key)
        if isinstance(value, Mapping):
            window = {name: value[name] for name in ("usedPercent", "windowDurationMins")
                      if _nonnegative(value.get(name)) is not None}
            reset = reset_epoch(value.get("resetsAt"))
            if reset is not None:
                window["resetsAt"] = reset
            observations[key] = window
    if observations:
        result["windows"] = observations
    reset = reset_epoch(observed.get("resetsAt"))
    if reset is not None:
        result["resets_at"] = reset
    return result


def _codex_quota_fields(observed):
    quota = _quota_fields(observed)
    if "resets_at" in quota:
        return quota
    resets = []
    for bucket in ("primary", "secondary"):
        window = observed.get(bucket)
        if not isinstance(window, Mapping):
            continue
        used, reset = window.get("usedPercent"), reset_epoch(window.get("resetsAt"))
        if type(used) in (int, float) and math.isfinite(used) and used >= 100 and reset is not None:
            resets.append(reset)
    if resets:
        quota["resets_at"] = max(resets)
    return quota


class Client:
    def __init__(self, provider, transport):
        if provider not in PROVIDERS:
            raise ClientError("Benchmark provider must be codex or claude.")
        self.provider = provider
        self.transport = transport

    def verify(self, harness, *, mode, max_tool_dispatches=None):
        try:
            model = model_id(self.provider, harness)
            if harness.get("provider") != self.provider:
                raise ClientError("Provider adapter and harness do not match.")
            if harness.get("workflow") not in {"flightcheck", "ordinary"}:
                raise ClientError("Workflow must be flightcheck or ordinary.")
            if harness.get("effort") not in {"minimal", "low", "medium", "high", "xhigh", "max"}:
                raise ClientError("Choose a supported explicit effort level.")
            if mode == "synthetic":
                if not getattr(self.transport, "synthetic", False):
                    raise ClientError("Synthetic mode requires the provider-free connection; native execution is blocked.")
            elif mode == "live":
                if isinstance(self.transport, NativeConnection):
                    self.transport.verify(harness, max_tool_dispatches)
                else:
                    raise ClientError("Live execution requires the native provider connection.")
            else:
                raise ClientError("Unknown execution mode.")
        except (ClientError, OSError, subprocess.SubprocessError) as error:
            return {"ready": False, "reason": str(error)}
        return {"ready": True, "model": model, "effort": harness["effort"], "workflow": harness["workflow"],
                "connection": "synthetic" if mode == "synthetic" else "native"}

    def quota_snapshot(self, harness, *, mode):
        """Read live or synthetic allowance evidence without requesting a turn."""
        probe = getattr(self.transport, "quota_snapshot", None)
        if (harness.get("provider") != self.provider or not callable(probe)
                or (mode == "live" and not isinstance(self.transport, NativeConnection))
                or (mode == "synthetic" and not getattr(self.transport, "synthetic", False))
                or mode not in {"live", "synthetic"}):
            return None
        try:
            return probe(harness)
        except (ClientError, OSError, subprocess.SubprocessError):
            return None

    def request(self, phase, prompt, harness, *, timeout, workspace, checkpoint, start_by=None, deadline=None):
        if phase not in PHASES or not isinstance(prompt, str) or not prompt.strip() or timeout <= 0:
            raise ClientError("Invalid role, prompt, or turn timeout.")
        prior_session = _checkpoint_session(checkpoint, provider=self.provider)
        model = model_id(self.provider, harness)
        workflow = "ordinary" if phase == "audit" else harness["workflow"]
        value = _json(prompt)
        if not isinstance(value, dict):
            raise ClientError("The benchmark prompt must be a JSON object.")
        instructions = value.get("flightcheck_instructions")
        if workflow == "flightcheck":
            if not isinstance(instructions, str) or not instructions.strip():
                raise ClientError("FlightCheck requires the pinned treatment instructions.")
        elif "flightcheck_instructions" in value:
            raise ClientError("An ordinary or audit role received FlightCheck treatment instructions.")
        request = {"phase": phase, "prompt": prompt, "harness": harness, "timeout": timeout,
                   "workspace": workspace, "checkpoint": checkpoint, "model": model,
                   "start_by": start_by, "deadline": deadline, "workflow": workflow,
                   "treatment_instructions": instructions}
        reply = self.transport(request)
        native_response = None
        if self.provider == "codex":
            data = _codex_frames(reply)
        elif isinstance(self.transport, NativeConnection):
            data, native_response = reply
        else:
            data = _claude_frames(reply, phase)
        try:
            payload, settings, session, counters, stop = data
            if settings.get("provider") != NATIVE_PROVIDER[self.provider]:
                raise ClientError(f"Observed provider does not match the frozen {phase} role.")
            if settings.get("model") != model or settings.get("effort") != harness["effort"]:
                raise ClientError("Observed provider model or effort does not match the frozen harness.")
            activation = {
                "codex": "codex-subagent-message",
                "claude": "claude-native-prompt-flag",
            }[self.provider]
            if getattr(self.transport, "synthetic", False):
                activation = "synthetic"
            if (settings.get("workflow") != workflow
                    or settings.get("treatment") != _treatment_identity(request, activation)):
                raise ClientError("Observed workflow does not match the frozen role.")
            if not _safe_session_identity(session, self.provider):
                raise ClientError("Provider session identity is unavailable.")
            if prior_session is not None and session != prior_session:
                raise ClientError("Provider did not resume the checkpoint session.")
            if isinstance(self.transport, NativeConnection):
                kinds = {"codex": "codex-supervisor-subagent", "claude": "claude-native-agent"}
                name = session if self.provider == "codex" else f"flightcheck-benchmark-{phase}"
                expected_agent = {"kind": kinds[self.provider], "role": phase, "name": name}
                observed_agent = settings.get("native_agent")
                if self.provider == "codex" and isinstance(observed_agent, Mapping):
                    observed_agent = {key: observed_agent.get(key) for key in expected_agent}
                if observed_agent != expected_agent:
                    raise ClientError("Native agent identity does not match the benchmark role.")
            if stop is None:
                result = _result(phase, _json(payload)) if self.provider == "codex" else payload
                if "tools" in result:
                    result["continuation"] = session
            else:
                result = {"quota": stop, "continuation": session}
            result.update(session=session, effective=settings, usage=_usage(self.provider, counters))
            if native_response is not None:
                result["native_response"] = native_response
            return result
        except ClientError as exc:
            if native_response is None:
                raise
            raise ClaudeReplyError(str(exc), native_response) from exc


def client(provider, transport=None, *, agent_dir=None):
    return Client(provider, NativeConnection(provider, agent_dir=agent_dir) if transport is None else transport)


def synthetic_transport(provider, response_function):
    """Return an in-memory provider transcript generated from local responses."""
    def exchange(request):
        answer = dict(response_function(request))
        harness = request["harness"]
        effective = answer.pop("effective", {})
        model = effective.get("model", request["model"])
        effort = effective.get("effort", harness["effort"])
        workflow = effective.get("workflow", request["workflow"])
        treatment = effective.get("treatment", _treatment_identity(request, "synthetic"))
        session = answer.pop("session", "offline-" + provider)
        usage = answer.pop("usage", None)
        quota = answer.pop("quota", None)
        if provider == "codex":
            identity = {"id": 10, "result": {"thread": {"id": session}, "model": model,
                        "reasoningEffort": effort, "workflow": workflow,
                        "modelProvider": effective.get("provider", NATIVE_PROVIDER[provider]),
                        "treatment": treatment}}
            if quota is not None:
                return [identity, {"method": "account/rateLimits/updated", "params": {
                    "rateLimits": {"rateLimitReachedType": "rate_limit_reached", **quota}}},
                    {"method": "turn/completed", "params": {"turn": {
                        "status": "failed", "error": {"codexErrorInfo": "usageLimitExceeded"}}}}]
            if usage and "tokens" in usage and "totalTokens" not in usage:
                usage = {"totalTokens": usage["tokens"]}
            return [identity, {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": {"last": usage}}},
                    {"method": "item/completed", "params": {"item": {"type": "agentMessage", "phase": "final_answer",
                                                                    "text": json.dumps(answer)}}},
                    {"method": "turn/completed", "params": {"turn": {"status": "completed"}}}]
        identity = {"type": "system", "subtype": "init", "session_id": session, "model": model,
                    "effort": effort, "workflow": workflow, "treatment": treatment}
        if quota is not None:
            return [identity, {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", **quota}}]
        if usage and "tokens" in usage and "input_tokens" not in usage:
            usage = {"input_tokens": usage["tokens"], "output_tokens": 0,
                     "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        return [identity, {"type": "result", "subtype": "success", "is_error": False, "usage": usage,
                           "structured_output": {"reply": answer}}]

    exchange.synthetic = True
    exchange.quota_snapshot = getattr(response_function, "quota_snapshot", None)
    return exchange


class AppServer:
    """Bounded JSON-RPC transport using the installed Codex client over stdio."""

    def __init__(self, executable, cwd, timeout, *, model=None, effort=None):
        args = [executable, "--disable", "hooks", "--disable", "shell_tool",
                "--disable", "shell_snapshot", "--disable", "unified_exec",
                "--disable", "multi_agent", "--disable", "memories",
                "--disable", "skill_mcp_dependency_install", "--enable", "skip_host_skill_discovery",
                "-c", 'model_provider="openai"', "-c", 'web_search="disabled"',
                "-c", 'developer_instructions=""', "-c", f"project_doc_max_bytes={MAX_PROJECT_INSTRUCTIONS}",
                "-c", "mcp_servers={}", "-c", "plugins={}",
                "-c", 'chatgpt_base_url="https://chatgpt.com/backend-api/"']
        if model:
            args.extend(["-c", "model=" + json.dumps(model)])
        if effort:
            args.extend(["-c", "model_reasoning_effort=" + json.dumps(effort)])
        args.extend(["app-server", "--listen", "stdio://"])
        self.process = subprocess.Popen(args, cwd=cwd, env=user_environment(), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.select = selectors.DefaultSelector()
        self.select.register(self.process.stdout, selectors.EVENT_READ)
        self.deadline = time.monotonic() + timeout
        self.buffer = bytearray()
        self.events = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.select.close()
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(message).encode() + b"\n")
            self.process.stdin.flush()
        except BrokenPipeError:
            raise ClientError("The Codex app-server exited before accepting the request.") from None

    def receive(self):
        while b"\n" not in self.buffer:
            delay = self.deadline - time.monotonic()
            if delay <= 0 or not self.select.select(delay):
                raise ClientError("Codex app-server timed out.")
            data = os.read(self.process.stdout.fileno(), 65536)
            if not data:
                raise ClientError("Codex app-server closed before returning a complete result.")
            self.buffer.extend(data)
            if len(self.buffer) > MAX_FRAME_BYTES:
                raise ClientError("Codex app-server sent an oversized result.")
        line, _, rest = self.buffer.partition(b"\n")
        self.buffer = bytearray(rest)
        self.events += 1
        if self.events > MAX_NATIVE_EVENTS:
            raise ClientError("Codex app-server sent too many result records.")
        event = _json(line.decode("utf-8", errors="replace"))
        if not isinstance(event, dict):
            raise ClientError("Codex app-server emitted an invalid message.")
        if "id" in event and "method" in event:
            self.send({"id": event["id"], "error": {"code": -32601, "message": "Benchmark denied client-side request."}})
        return event

    def call(self, request_id, method, params):
        self.send({"id": request_id, "method": method, "params": params})
        while True:
            record = self.receive()
            if record.get("id") == request_id and "method" not in record:
                if "error" in record or not isinstance(record.get("result"), dict):
                    raise ClientError("Codex app-server rejected " + method + ".")
                return record

    def initialize(self):
        self.call(1, "initialize", {"clientInfo": {"name": "flightcheck-benchmark", "version": "1"}})
        self.send({"method": "initialized"})


def _executable(provider, requested):
    path = shutil.which(requested or provider)
    if path is None or not os.access(path, os.X_OK):
        raise ClientError(f"The {provider} executable is unavailable.")
    return os.path.realpath(path)


def _native_subprocess(args, *, cwd=None, input_text="", timeout, capture=False):
    try:
        completed = subprocess.run(args, input=input_text, text=True, encoding="utf-8", errors="replace", cwd=cwd,
                                   env=user_environment(claude=True), stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
                                   timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise NativeTurnTimeout("The native client timed out.") from None
    if capture:
        return completed
    if completed.returncode:
        raise ClientError("The native client exited unsuccessfully.")
    if len(completed.stdout) > MAX_FRAME_BYTES:
        raise ClientError("The native client returned too much output.")
    return completed.stdout


def _codex_quota_snapshots(allowance, model, now):
    """Keep each applicable quota window under its own identity."""
    if not isinstance(allowance, Mapping):
        return None
    account = allowance.get("accountId")
    if not isinstance(account, str) or not account:
        return None
    account_key = hashlib.sha256(account.encode()).hexdigest()
    shared = allowance.get("rateLimits")
    if not isinstance(shared, Mapping):
        return None
    by_id = allowance.get("rateLimitsByLimitId")
    if by_id is not None and not isinstance(by_id, Mapping):
        return None
    shared_id = shared.get("limitId") or "codex"
    if not isinstance(shared_id, str):
        return None
    buckets = {shared_id: shared}
    for key, value in (by_id or {}).items():
        if not isinstance(value, Mapping) or value.get("limitId") not in (None, key):
            return None
        if key == shared_id:
            if value != shared:
                return None
        elif key == "codex" or value.get("normalModelSlug") == model:
            buckets[key] = value
        elif not isinstance(value.get("normalModelSlug"), str) or not value["normalModelSlug"]:
            # An opaque additional bucket may apply to the selected model.
            return None
    evidence = []
    for bucket, snapshot in buckets.items():
        if not isinstance(bucket, str) or not bucket or snapshot.get("rateLimitReachedType"):
            return None
        for window_type in ("primary", "secondary"):
            window = snapshot.get(window_type)
            if window is None and window_type == "secondary":
                continue
            if not isinstance(window, Mapping):
                return None
            used = window.get("usedPercent")
            reset = window.get("resetsAt")
            duration = window.get("windowDurationMins")
            if (type(used) not in (int, float) or not 0 <= used <= 100
                    or type(reset) is not int or reset <= now
                    or type(duration) is not int or duration <= 0):
                return None
            name = f"{bucket}:{window_type}"
            evidence.append({
                "provider": "codex", "bucket": name, "window_id": f"{account_key}:{name}:{duration}:{reset}",
                "reset_at": reset, "observed_at": now, "used_percent": used,
                "source": "Codex account/rateLimits/read",
            })
    return evidence or None


def _codex_catalog(server):
    models = []
    cursor = None
    for page in range(20):
        params = {"limit": 50, "includeHidden": False}
        if cursor is not None:
            params["cursor"] = cursor
        response = server.call(40 + page, "model/list", params)["result"]
        for item in response.get("data", []):
            if item.get("hidden") or not item.get("displayName") or not item.get("model"):
                continue
            efforts = [effort["reasoningEffort"] for effort in item.get("supportedReasoningEfforts", [])
                       if isinstance(effort.get("reasoningEffort"), str)]
            models.append({"name": item["displayName"], "model_id": item["model"], "efforts": efforts})
        cursor = response.get("nextCursor")
        if cursor is None:
            return models
    raise ClientError("Codex model catalog exceeded the supported pagination bound.")


def catalog(provider, executable=None):
    """Read available model/effort names without requesting model work."""
    if provider not in PROVIDERS:
        raise ClientError("Benchmark provider must be codex or claude.")
    if provider == "claude":
        return {"provider": provider, "models": [],
                "reason": "Use the Claude Code /model picker for the current account, then enter the model name."}
    try:
        with AppServer(_executable(provider, executable), None, 15) as server:
            server.initialize()
            models = _codex_catalog(server)
    except (ClientError, OSError):
        return {"provider": provider, "models": [],
                "reason": "Codex model catalog unavailable. Select a model name in the native client."}
    return {"provider": provider, "models": models,
            "reason": None if models else "The Codex client did not advertise models."}


def _claude_account_sha256(auth):
    """Reconcile refreshed usage evidence to the active Claude identity."""
    account = auth.get("accountId")
    email = auth.get("email")
    organization = (auth.get("orgId") or auth.get("organizationId") or
                    auth.get("orgName") or auth.get("organizationName"))
    if isinstance(account, str) and account.strip():
        identity = ["account", account.strip(), organization if isinstance(organization, str) else None]
    elif isinstance(email, str) and email.strip() and isinstance(organization, str) and organization.strip():
        identity = ["organization-email", organization.strip(), email.strip().casefold()]
    else:
        return None
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode("utf-8")).hexdigest()


def _claude_quota_account(executable, observation):
    """Bind optional account telemetry to the pinned client and active identity."""
    result = _json(_native_subprocess([executable, "auth", "status"], timeout=10))
    if not isinstance(result, Mapping):
        return None
    account = _claude_account_sha256(result)
    if not account or observation.get("account_sha256") != account:
        return None
    digest = hashlib.sha256()
    with open(executable, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return account if observation.get("client_sha256") == digest.hexdigest() else None


def _owner_claude_quota_receipt(path):
    """Read the owner-scoped observation without following symlinks."""
    if not isinstance(path, str):
        return None
    path = Path(path)
    if not path.is_absolute() or path.parent.resolve(strict=True) != path.parent:
        return None
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        file = os.fstat(stream.fileno())
        if not stat.S_ISREG(file.st_mode) or file.st_uid != os.getuid() or file.st_mode & 0o077:
            return None
        data = stream.read(65537)
        if len(data) > 65536:
            return None
        try:
            return _json(data.decode("utf-8"))
        except UnicodeError:
            return None


def _claude_quota_snapshots(receipt, harness, account, now):
    """Normalize a current owner observation of all applicable Usage windows."""
    native = harness["native_observation"]
    if (not isinstance(receipt, Mapping) or receipt.get("schema") != "flightcheck.claude-usage/1"
            or receipt.get("source") not in {"Claude account Usage", "Claude Code /usage"}
            or receipt.get("complete") is not True or receipt.get("account_sha256") != account
            or receipt.get("client_sha256") != native["client_sha256"]
            or receipt.get("model_id") != model_id("claude", harness)
            or receipt.get("effort") != harness["effort"]):
        return None
    observed = receipt.get("observed_at")
    windows = receipt.get("windows")
    if type(observed) not in (int, float) or not 0 < observed <= now or not isinstance(windows, list) or not windows:
        return None
    evidence = []
    names = set()
    for window in windows:
        if not isinstance(window, Mapping):
            return None
        bucket, reset, used = window.get("bucket"), window.get("reset_at"), window.get("used_percent")
        if (not isinstance(bucket, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", bucket)
                or bucket in names or type(reset) is not int or reset <= now
                or type(used) not in (int, float) or not 0 <= used <= 100):
            return None
        names.add(bucket)
        evidence.append({
            "provider": "claude", "bucket": bucket, "window_id": f"{account}:{bucket}:{reset}",
            "reset_at": reset, "observed_at": observed, "used_percent": used,
            "source": receipt["source"] + " (owner observation)",
        })
    return evidence



def _safe_session_identity(session, provider):
    if not isinstance(session, str):
        return False
    if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._:-]*", session):
        return True
    return provider == "codex" and bool(re.fullmatch(r"/root(?:/[A-Za-z0-9_]+)+", session))


def _checkpoint_session(checkpoint, *, provider):
    if isinstance(checkpoint, Mapping):
        checkpoint = checkpoint.get("session") or checkpoint.get("continuation")
    if checkpoint is not None and not _safe_session_identity(checkpoint, provider):
        raise ClientError("Checkpoint has no safe native session identity.")
    return checkpoint


def _treatment_identity(request, activation):
    text = request["treatment_instructions"]
    return {"mode": request["workflow"], "activation": activation,
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None}


def _treatment_prompt(request):
    prompt = _json(request["prompt"])
    prompt.pop("flightcheck_instructions", None)
    return (json.dumps(prompt, ensure_ascii=False) +
            "\n\nBenchmark response protocol. Return one strict JSON object without markdown. "
            "A worker returns a unified diff as the patch string, never a direct workspace edit. "
            "A reviewer returns verdict APPROVE or REVISE and a findings string array. "
            "An independent audit returns a findings string array. "
            "If a controller tool is needed, return tools as an array of objects with argv argument arrays.")


class NativeConnection:
    """The CLI-backed connection. All actual model turns are behind live readiness."""

    def __init__(self, provider, *, agent_dir=None):
        self.provider = provider
        self.agent_dir = agent_dir

    def verify(self, harness, max_tool_dispatches):
        if max_tool_dispatches is not None:
            raise ClientError("Native tool metering is unqualified; a selected hard tool cap blocks live dispatch.")
        if self.provider == "codex":
            if self.agent_dir is None:
                raise ClientError("Codex benchmark roles need the supervising chat's native subagent bridge.")
            # The chat launches the requested model. A separate CLI sign-in
            # or catalog may be unavailable even when the chat can dispatch.
        else:
            executable = _executable(self.provider, harness.get("executable"))
            help_text = _native_subprocess([executable, "--help"], timeout=10)
            if any(flag not in help_text for flag in ("--agent ", "--agents ", "--append-system-prompt",
                                                       "--system-prompt-snapshot", "--restricted",
                                                       "--disable-slash-commands", "--setting-sources",
                                                       "--strict-mcp-config", "--json-schema ")):
                raise ClientError("Claude cannot bind the restricted native agent role and its structured output schema.")

    def quota_snapshot(self, harness):
        executable = _executable(self.provider, harness.get("executable"))
        if self.provider == "claude":
            # A native Usage panel receipt can supplement turn-time telemetry.
            observation = harness.get("native_observation")
            if not isinstance(observation, Mapping) or not observation.get("quota_snapshot_path"):
                return None
            receipt = _owner_claude_quota_receipt(observation["quota_snapshot_path"])
            if receipt is None:
                return None
            account = _claude_quota_account(executable, observation)
            return _claude_quota_snapshots(receipt, harness, account, time.time()) if account else None
        with AppServer(executable, None, 20) as server:
            server.initialize()
            allowance = server.call(3, "account/rateLimits/read", {})["result"]
            return _codex_quota_snapshots(allowance, model_id(self.provider, harness), time.time())

    def __call__(self, request):
        if self.provider == "codex":
            from . import benchmark_codex_agents

            if self.agent_dir is None:
                raise ClientError("Codex benchmark roles need the supervising chat's native subagent bridge.")
            return benchmark_codex_agents.exchange(self.agent_dir, request)
        executable = _executable(self.provider, request["harness"].get("executable"))
        return self._claude(executable, request)

    @staticmethod
    def _launch_timeout(request):
        now = time.time()
        start_by = request.get("start_by")
        if start_by is not None and now >= start_by:
            raise AdmissionExpired("Matched-block admission expired before the native model turn")
        deadline = request.get("deadline")
        timeout = request["timeout"] if deadline is None else min(request["timeout"], deadline - now)
        if timeout <= 0:
            raise AdmissionExpired("The operation deadline expired before the native model turn")
        return timeout

    def _claude(self, executable, request):
        harness = request["harness"]
        role = request["phase"]
        agent = f"flightcheck-benchmark-{role}"
        # Claude filters the schema's built-in output tool through the selected agent's tool list.
        agent_definition = {agent: {"description": f"FlightCheck benchmark {role}",
                                    "prompt": CLAUDE_AGENT_PROMPTS[role], "model": "inherit",
                                    "tools": [*CLAUDE_READ_TOOLS, CLAUDE_OUTPUT_TOOL]}}
        workspace = Path(request["workspace"]).resolve(strict=True)
        _verify_claude_instruction_isolation(workspace)
        settings = '{"disableAllHooks":true,"permissions":{"deny":["Write","Edit","MultiEdit","mcp__*"]}}'
        schema = _claude_schema_argument(role)
        args = [executable, "--print", "--verbose", "--output-format", "stream-json", "--restricted",
                "--json-schema", schema,
                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--tools", ",".join(CLAUDE_READ_TOOLS),
                "--settings", settings, "--model", request["model"], "--effort", harness["effort"],
                "--agents", json.dumps(agent_definition), "--agent", agent,
                "--disable-slash-commands", "--setting-sources", "", "--system-prompt-snapshot", "off"]
        if request["treatment_instructions"] is not None:
            args.extend(["--append-system-prompt", request["treatment_instructions"]])
        prior = _checkpoint_session(request.get("checkpoint"), provider="claude")
        if prior:
            args.extend(["--resume", prior])
        prompt = _treatment_prompt(request)
        completed = _native_subprocess(args, cwd=workspace, input_text=prompt,
                                       timeout=self._launch_timeout(request), capture=True)
        native = {"stdout": completed.stdout, "stderr": completed.stderr, "exit_code": completed.returncode,
                  "schema_sha256": hashlib.sha256(schema.encode()).hexdigest()}
        try:
            events = _claude_native_events(completed.stdout, role)
            for event in events:
                if event.get("type") != "system" or event.get("subtype") != "init":
                    continue
                if event.get("effort") not in (None, harness["effort"]):
                    raise ClientError("Claude Code changed the frozen effort.")
                if prior and event.get("session_id") != prior:
                    raise ClientError("Claude Code did not resume the frozen session.")
                event["effort"] = harness["effort"]
                event["workflow"] = request["workflow"]
                event["treatment"] = _treatment_identity(request, "claude-native-prompt-flag")
                event["native_agent"] = {"kind": "claude-native-agent", "role": role, "name": agent}
            data = _claude_frames(events, role)
            if completed.returncode and data[-1] is None:
                raise ClientError(f"Claude {role} exited with code {completed.returncode} during structured output.")
        except ClientError as exc:
            reason = str(exc)
            if completed.returncode and completed.stderr.strip():
                reason += " " + completed.stderr.strip()
            raise ClaudeReplyError(reason, native) from exc
        return data, native


def _read_instructions(path):
    if path.is_symlink() or not path.is_file():
        raise ClientError("The native instruction source is not a regular file.")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_PROJECT_INSTRUCTIONS + 1)
        return data.decode("utf-8")
    except UnicodeError:
        raise ClientError("The native instruction source is not UTF-8.") from None


def _ordinary_instructions(path, *, reject_imports=False):
    text = _read_instructions(path)
    if (len(text.encode("utf-8")) > MAX_PROJECT_INSTRUCTIONS or FLIGHTCHECK_REFERENCE.search(text)
            or (reject_imports and re.search(r"(?:^|\s)@[^\s]+", text))):
        raise ClientError("A native instruction file could implicitly select a benchmark treatment.")
    return text


def _verify_claude_instruction_isolation(workspace):
    # Restricted mode disables ambient settings and commands. Separately
    # reject potential memory-file treatment overrides before starting a turn.
    configured = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    home_instructions = configured / "CLAUDE.md"
    if home_instructions.exists() or home_instructions.is_symlink():
        raise ClientError("Claude has an ambient user instruction file outside the assigned checkout.")
    for parent in workspace.parents:
        for candidate in (parent / "CLAUDE.md", parent / "CLAUDE.local.md", parent / ".claude/CLAUDE.md"):
            if candidate.exists() or candidate.is_symlink():
                raise ClientError("Claude has ambient ancestor instructions outside the assigned checkout.")
    for listing, directories, files in os.walk(workspace, followlinks=False):
        directories[:] = [directory for directory in directories if directory != ".git"]
        for filename in ("CLAUDE.md", "CLAUDE.local.md"):
            if filename in files:
                _ordinary_instructions(Path(listing) / filename, reject_imports=True)
