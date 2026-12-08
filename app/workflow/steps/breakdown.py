# -*- coding: utf-8 -*-
"""步骤 3：爆款视频方法拆解 + 迁移。输入 primary_product_name（链 A 选出的商品）
+ benchmark_1/2/3（链 B 独立视频榜样本）+ finished_video + video_evidence。
输出 breakdown_report（8 小节：含结构基线/分镜占比、决策障碍与可迁移判定；每节先写样本做法再写应用做法，总时长 58 秒）。
样本视频的商品/价格/功效/数值不得带入主推商品产出。"""
from app.llm import client as llm_client
from app.workflow.inputs import RunInput
from app.workflow.products import Product
from app.workflow.steps.common import call_llm


async def breakdown(
    inp: RunInput,
    primary: Product,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
    video_evidence: str = "",
    video_benchmarks: list | None = None,
    video_source: str = "",
):
    # 只有蝉妈妈实时视频榜样本才填入 benchmark；样例视频只作为离线演示证据，
    # 不冒充用户表单里手填的“爆款视频样本”。
    videos = (video_benchmarks or []) if video_source.startswith("chanmama") else []
    titles = [str(v.get("title") or "").strip() for v in videos[:3]]
    titles = [t for t in titles if t]
    if len(titles) < 3:
        titles += [
            str(x or "").strip()
            for x in (inp.benchmark_1, inp.benchmark_2, inp.benchmark_3)
            if str(x or "").strip()
        ][: 3 - len(titles)]
    titles += [""] * (3 - len(titles))

    evidence = video_evidence or (
        "未获取：本次没有蝉妈妈爆款视频榜证据，按共性拆解方法并应用到主推商品，禁止编造视频数据。"
    )
    if video_source == "unavailable":
        evidence += "\n本轮未匹配自动视频样本。仅提供通用方法；手工输入如无可核实内容，只标为待核，不得写作真实样本结论。"
    ctx = {
        "primary_product_name": primary.full_name,
        "benchmark_1": titles[0],
        "benchmark_2": titles[1],
        "benchmark_3": titles[2],
        "finished_video": inp.finished_video,
        "video_evidence": evidence,
    }
    res, duration_ms = await call_llm("breakdown", ctx, cfg, chat_fn)
    return res.text, res, duration_ms
