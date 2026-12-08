# -*- coding: utf-8 -*-
"""模型供应商预设（OpenAI 兼容接口）。

注意火山方舟的特殊性：Ark 的 chat/completions 里 `model` 字段填的是
推理接入点 Endpoint ID（形如 ep-xxxx），不是模型名。后台配置页
对此有专门提示；默认先填占位符，管理员录入真实 Endpoint ID 后
再做连接测试。
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderPreset:
    provider: str
    label: str
    base_url: str
    model: str
    note: str = ""


PRESETS: dict[str, ProviderPreset] = {
    "doubao": ProviderPreset(
        provider="doubao",
        label="豆包（火山方舟）",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="ep-xxxxxxxxxxxxxxxx",
        note="model 请填火山方舟推理接入点 Endpoint ID（ep-开头），不是模型名。",
    ),
    "deepseek": ProviderPreset(
        provider="deepseek",
        label="DeepSeek",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
        note="",
    ),
    "openai": ProviderPreset(
        provider="openai",
        label="OpenAI 兼容",
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        note="任意 OpenAI 兼容接口均可填 base_url + model。",
    ),
    "teleai": ProviderPreset(
        provider="teleai",
        label="天翼 AI（星辰）",
        base_url="https://api-maas.teleai.com.cn/v1",
        model="Xing4.1-Preview",
        note="已自动适配 max_completion_tokens 并关闭深度思考，省 token；Key 在天翼 AI 平台获取。",
    ),
    "mock": ProviderPreset(
        provider="mock",
        label="Mock（测试替身）",
        base_url="",
        model="mock",
        note="不调任何接口，返回固定测试文本，仅用于本机自测。",
    ),
}
