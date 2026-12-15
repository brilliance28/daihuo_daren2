# -*- coding: utf-8 -*-
"""OpenAI 兼容模型客户端。

- 同一个调用入口服务所有步骤（选品/拆解/重写/去违规/拍摄/模板），
  每次调用返回 {text, usage, duration_ms, model}，供 run_steps 记账。
- 超时 + 重试：网络错 / 5xx / 429 才重试（指数退避），4xx 不重试。
- Mock 供应商：不联网，返回固定文本，仅用于本机自测与演示。
"""
import asyncio
import logging
import os
import time
from urllib.parse import urlsplit
from dataclasses import dataclass, replace

import httpx

from app.llm.providers import PRESETS

# 可重试的状态码：429 限流与 5xx 服务端错误
RETRYABLE_STATUS = {429, 500, 502, 503, 504}

logger = logging.getLogger("llm.client")

# 国内模型网关直连，避免继承沙盒/办公网络代理；海外域名保留默认代理支持。
DOMESTIC_LLM_SUFFIXES = (
    ".cn", ".com.cn", "teleai.com.cn", "aliyuncs.com", "deepseek.com",
    "volces.com", "bigmodel.cn", "moonshot.cn", "baidubce.com", "tencent.com",
)


def uses_direct_connection(base_url: str) -> bool:
    host = (urlsplit(base_url or "").hostname or "").lower().rstrip(".")
    return any(host == suffix.lstrip(".") or host.endswith(suffix)
               for suffix in DOMESTIC_LLM_SUFFIXES)


def _proxy_env_names() -> str:
    """当前进程里实际存在的代理环境变量名（只报名不报值，Key 安全）。"""
    names = [k for k in os.environ
             if k.upper() in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
             and os.environ[k].strip()]
    return ",".join(names) or "无"


def connection_plan(base_url: str) -> list[tuple[bool, str]]:
    """连接尝试顺序：优先已验证可用的通道，失败后交叉回退一次。

    国内网关（teleai 等）先直连——后台连接测试已实测直连可用；
    直连 ConnectError 时再试系统代理（个别网络环境必须走代理出网）。
    海外域名反之。所有 LLM 入口共用本计划，不再分叉。
    """
    direct_first = uses_direct_connection(base_url)
    plan = [(False, "直连"), (True, "系统代理")]
    return plan if direct_first else list(reversed(plan))


@dataclass
class LLMResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    duration_ms: int = 0
    model: str = ""
    provider: str = ""


@dataclass
class LLMConfig:
    provider: str
    base_url: str
    model: str
    api_key: str
    timeout_s: float = 180.0
    max_retries: int = 2
    temperature: float = 0.5
    max_tokens: int = 4096
    # 天翼 AI（teleai）兼容参数：max_completion_tokens 替代已弃用的 max_tokens；
    # 关闭深度思考以节省 token（思考 token 也计费）。仅当 base_url 命中该网关时启用。
    teleai_compat: bool = False
    config_id: int | None = None


class LLMError(Exception):
    """模型调用失败：message 直接展示给用户（不含 Key）。"""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class FailoverError(LLMError):
    def __init__(self, attempts: list[dict]):
        super().__init__("模型顺延链调用失败：" + "、".join(x["reason"] for x in attempts))
        self.attempts = attempts


def failure_reason(exc):
    cause = exc.__cause__ if isinstance(exc, LLMError) else exc
    if isinstance(cause, (TimeoutError, httpx.TimeoutException)):
        return "TIMEOUT"
    if isinstance(cause, (httpx.NetworkError, httpx.ProxyError, httpx.RemoteProtocolError)):
        return "CONNECTION_ERROR"
    status = getattr(exc, "status_code", None)
    if status == 429 or (status is not None and 500 <= status <= 599):
        return f"HTTP_{status}"
    return None


def call_metadata(effective, attempts):
    count = (sum(1 for x in attempts if x.get("reason") != "GLOBAL_MODEL_LOCKED")
             if effective else max(0, len(attempts) - 1))
    return {"actual_model": effective.model if effective else None,
            "actual_model_config_id": effective.config_id if effective else None,
            "actual_provider": effective.provider if effective else None,
            "failover_used": count > 0, "failover_count": count, "failover_reasons": attempts}


def _bounded_timeout(cfg, timeout_cap_s=None) -> float:
    """单次调用超时：默认遵循模型配置自身的 timeout_s，调用方可按需封顶。"""
    timeout = cfg.timeout_s
    if timeout_cap_s is not None:
        timeout = min(timeout, timeout_cap_s)
    return max(0.1, timeout)


async def chat_with_failover(configs, messages: list[dict], *, chat_fn=None,
                             timeout_cap_s=None, **kwargs):
    """只消费内存快照；没有备用时保持 2A 单模型参数与行为。

    超时口径：默认按各模型配置自身的 timeout_s 执行，长文本生成步骤不再被
    固定秒数硬截断；参数提取这类短响应场景由调用方传入 timeout_cap_s，
    对整条链（主模型与全部备用）统一封顶，故障时快速顺延或失败。
    """
    fn = chat_fn or chat
    if len(configs) == 1:
        cfg = configs[0]
        single_timeout = _bounded_timeout(cfg, timeout_cap_s)
        retries = 0 if timeout_cap_s is not None else max(0, int(cfg.max_retries or 0))
        bounded = replace(cfg, timeout_s=single_timeout, max_retries=retries)
        outer_timeout = single_timeout * (retries + 1) + max(5.0, retries * 2.0)
        try:
            result = await asyncio.wait_for(fn(bounded, messages, **kwargs), timeout=outer_timeout)
            if not result.text.strip():
                raise LLMError("模型返回空内容")
            return result, cfg, []
        except Exception as exc:
            reason = failure_reason(exc) or "MODEL_REQUEST_FAILED"
            raise FailoverError([{"model_config_id": cfg.config_id, "reason": reason}]) from exc
    attempts = []
    for candidate in configs:
        timeout = _bounded_timeout(candidate, timeout_cap_s)
        bounded = replace(candidate, timeout_s=timeout, max_retries=0)
        try:
            result = await asyncio.wait_for(fn(bounded, messages, **kwargs), timeout=timeout)
            if not result.text.strip():
                raise LLMError("模型返回空内容")
            return result, candidate, attempts
        except Exception as exc:
            reason = failure_reason(exc)
            attempts.append({"model_config_id": candidate.config_id, "reason": reason or "MODEL_REQUEST_FAILED"})
            if not reason:
                raise FailoverError(attempts) from exc
    raise FailoverError(attempts)


_MOCK_TEXT = (
    "[Mock 测试替身] 本段为占位文本，未调用真实模型。\n"
    "请在后台录入真实 API Key 并通过连接测试后，再跑全链路。"
)


async def chat(
    cfg: LLMConfig,
    messages: list[dict],
    *,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> LLMResult:
    """调一次 chat completions。返回文本 + Token 用量 + 耗时。"""
    started = time.perf_counter()
    if cfg.provider == "mock":
        await asyncio.sleep(0.05)
        return LLMResult(
            text=_MOCK_TEXT,
            prompt_tokens=10,
            completion_tokens=20,
            total_tokens=30,
            duration_ms=int((time.perf_counter() - started) * 1000),
            model="mock",
            provider="mock",
        )

    url = cfg.base_url.rstrip("/") + "/chat/completions"
    limit = cfg.max_tokens if max_tokens is None else max_tokens
    if cfg.teleai_compat:
        # 天翼 AI：max_tokens 已弃用；关闭深度思考可少耗 token（含推理 token 计费）。
        body = {
            "model": cfg.model,
            "messages": messages,
            "temperature": cfg.temperature if temperature is None else temperature,
            "max_completion_tokens": limit,
            "chat_template_kwargs": {"enable_thinking": False},
        }
    else:
        body = {
            "model": cfg.model,
            "messages": messages,
            "temperature": cfg.temperature if temperature is None else temperature,
            "max_tokens": limit,
            "top_p": 1,
        }
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }
    last_err: Exception | None = None
    attempts = cfg.max_retries + 1
    plan = connection_plan(cfg.base_url)
    host = urlsplit(cfg.base_url or "").hostname or ""
    tried_modes: list[str] = []
    for attempt in range(attempts):
        # 每次尝试都新建连接（原行为），通道按计划轮换：先走已验证通道，
        # ConnectError 时交叉回退（直连 ↔ 系统代理），不再一条路走到黑。
        trust_env, mode = plan[attempt % len(plan)]
        tried_modes.append(mode)
        try:
            async with httpx.AsyncClient(
                    timeout=cfg.timeout_s,
                    trust_env=trust_env) as client:
                resp = await client.post(url, json=body, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                text = (choice.get("message") or {}).get("content") or ""
                usage = data.get("usage") or {}
                return LLMResult(
                    text=text,
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                    total_tokens=int(usage.get("total_tokens") or 0),
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    model=cfg.model,
                    provider=cfg.provider,
                )
            if resp.status_code in RETRYABLE_STATUS and attempt < attempts - 1:
                await asyncio.sleep(2 ** attempt)
                continue
            detail = ""
            try:
                detail = str(resp.json())[:300]
            except Exception:
                detail = resp.text[:300]
            raise LLMError(
                f"模型调用失败（HTTP {resp.status_code}）：{detail}",
                status_code=resp.status_code,
            )
        except LLMError:
            raise
        except Exception as exc:  # 网络错 / 超时：可重试
            last_err = exc
            logger.warning("LLM 连接异常 host=%s mode=%s attempt=%d: %s: %s",
                           host, mode, attempt + 1, type(exc).__name__, str(exc)[:200])
            if attempt < attempts - 1:
                await asyncio.sleep(2 ** attempt)
                continue
            # httpx.ReadTimeout / ConnectError 等异常常不带消息（str 为空），
            # 必须带上异常类名，否则界面只剩「模型调用失败（网络/超时）：」空详情。
            # 追加可诊断信息：实际请求的 host、尝试过的通道、代理环境变量名（不含值）。
            detail = str(exc).strip()
            label = f"{type(exc).__name__}" + (f"：{detail}" if detail else "")
            label += (f"（host={host}，已尝试通道：{'→'.join(tried_modes)}，"
                      f"进程代理环境变量：{_proxy_env_names()}）")
            raise LLMError(f"模型调用失败（网络/超时 {label}）") from exc
    label = type(last_err).__name__ if last_err is not None else "未知错误"
    detail = str(last_err).strip() if last_err is not None else ""
    label = label + (f"：{detail}" if detail else "")
    label += (f"（host={host}，已尝试通道：{'→'.join(tried_modes)}，"
              f"进程代理环境变量：{_proxy_env_names()}）")
    raise LLMError(f"模型调用失败：{label}")


def preset_for(provider: str):
    return PRESETS.get(provider)


def is_teleai_base_url(base_url: str) -> bool:
    """识别天翼 AI 开放平台网关，用于启用省 token 的兼容参数。"""
    return "api-maas.teleai.com.cn" in (base_url or "").lower()
