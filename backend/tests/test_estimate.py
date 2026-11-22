from app.jobs.estimate import estimate_seconds


def test_estimate_accounts_for_first_chunk_and_small_documents():
    # 実機の確認：技術文書 814 トークン・2チャンク（最初 377）で実測 128 秒
    est = estimate_seconds(814, 2, 4, first_tokens=377)
    assert 110 <= est <= 160
    # 最初のチャンクを考えないと短く出すぎる（以前の式では約 70 秒）
    assert est > estimate_seconds(814, 2, 4)


def test_estimate_for_long_documents_uses_parallel_rate():
    # 書籍1冊（約 13 万トークン、110 チャンク）：約 3 時間（要件定義書 7.1 の目安）
    est = estimate_seconds(130_000, 110, 4, first_tokens=400)
    assert 2.7 * 3600 <= est <= 3.3 * 3600
