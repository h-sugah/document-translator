"""所要時間の目安（PoC と実機の確認の実測値から）。"""
from __future__ import annotations

# 並列数ごとの全体の速さ（tok/s）。PoC：1件 約 6、2件 約 8、4件 約 11.7
_RATE = {1: 6.0, 2: 8.0, 3: 10.0, 4: 12.0}
OVERHEAD_SEC_PER_CHUNK = 3.0  # 1回あたりの固定のオーバーヘッド（PoC）


def tokens_per_sec(parallel: int) -> float:
    return _RATE.get(parallel, 12.0 if parallel > 4 else 6.0)


def estimate_seconds(src_tokens: int, chunks: int, parallel: int, first_tokens: int = 0) -> int:
    """訳文のトークン数は原文とほぼ同じ（PoC）として、生成にかかる時間を見積もる。

    - first_tokens：文体を判定するために1つだけで訳す最初のチャンクの大きさ（その間は並列にならない）
    - チャンクが並列数より少ないときは、チャンクの数までしか並列にならない
    （実機の確認で、短い文書の目安が実際の半分ほどになっていたため、2026-11-18 に見直した）
    """
    p = max(parallel, 1)
    first = min(first_tokens, src_tokens)
    rest_chunks = max(chunks - (1 if first else 0), 1)
    effective = max(1, min(p, rest_chunks))
    seconds = first / tokens_per_sec(1) + (src_tokens - first) / tokens_per_sec(effective)
    return int(seconds + chunks * OVERHEAD_SEC_PER_CHUNK / effective)
