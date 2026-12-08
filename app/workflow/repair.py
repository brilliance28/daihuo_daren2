# -*- coding: utf-8 -*-
"""价格自动修正（确定性后处理，写在日志里、可审计）。

触发条件：模型在正文里把某款候选商品的到手价写错
（如备选 179 写成 189）。修正规则很保守：
- 只处理“到手价：N元”形态；
- 只在同一行内出现且仅出现一款候选商品品名时才改；
- 改成该商品在候选表里的价格，并记录一条修正记录；
- 无法归属的错误价格不碰，留给校验器报 validation_failed。
"""
import re

from app.workflow.products import Product


def repair_prices(text: str, products: list[Product]) -> tuple[str, list[str]]:
    if not text or not products:
        return text, []
    lines = text.split("\n")
    repairs: list[str] = []
    for i, line in enumerate(lines):
        mentioned = [p for p in products if p.full_name in line or p.title in line]
        if len(mentioned) != 1:
            continue
        prod = mentioned[0]

        def _fix(m: re.Match) -> str:
            num = int(m.group(1))
            if num != prod.price:
                repairs.append(
                    f"{prod.full_name}：到手价 {num} 元 → {prod.price} 元（按候选表修正）"
                )
                return m.group(0).replace(str(num), str(prod.price), 1)
            return m.group(0)

        lines[i] = re.sub(r"到手价[：:]\s*(\d+)\s*元", _fix, line)
    return "\n".join(lines), repairs
