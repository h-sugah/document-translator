"""翻訳の質の評価に使う文書と、確かめる訳語（2026-11-21）。

文書はプロジェクトの `.eval-docs/` に置く（同期の対象外。PDF・EPUB は第三者の文書なので、プロジェクトには含めない）。
`terms` は、文書の中で何度も出てくる語と、これまでの翻訳で実際に出た訳し方の候補。
2つ以上の候補が同じ文書の訳文に混在していれば「訳語の揺れ」として数える。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Case:
    name: str
    file: str
    sections: list[int] | None  # None は全体。タイトルで選ぶときは section_titles
    preset_context: str
    history_pairs: int = 1
    section_titles: list[str] | None = None
    terms: dict[str, list[str]] = field(default_factory=dict)  # 原語 → 訳語の候補（正規表現）


CASES = [
    Case("keeper", "keeper.md", None, "小説。", 2,
         terms={"logbook": ["航海日誌", "(?<!航海)日誌", "記録帳", "ログブック"],
                "lighthouse": ["灯台"], "lamp": ["ランプ", "灯火", "灯り"]}),
    Case("relaykit", "relaykit-guide.md", None, "ソフトウェアの技術文書。", 1,
         terms={"dead-letter queue": ["デッドレターキュー", "デッドレター・キュー", "配信不能キュー"],
                "batch": ["バッチ"], "upstream": ["アップストリーム", "上流"]}),
    Case("q3", "q3-report.txt", None, "ビジネス文書。", 1,
         terms={"clearance program": ["クリアランスプログラム", "クリアランスセール", "クリアランス施策", "在庫一掃"],
                "inventory": ["在庫"], "supplier": ["サプライヤー", "供給業者", "仕入先"]}),
    Case("attention", "attention.pdf", None, "学術論文。分野：機械学習（自然言語処理）", 1,
         section_titles=["Introduction", "Background", "Why Self-Attention"],
         terms={"sequence": ["系列", "シーケンス"], "attention": ["アテンション", "注意機構", "注意(?!機構)"],
                "self-attention": ["自己アテンション", "セルフアテンション", "自己注意"],
                "recurrent": ["再帰型", "リカレント", "回帰型"]}),
    Case("alice", "alice.epub", None, "小説（児童文学）。主な登場人物：Alice（少女）、the White Rabbit", 2,
         section_titles=["I: Down the Rabbit-Hole"],
         terms={"White Rabbit": ["白ウサギ", "白いウサギ", "白兎", "白うさぎ", "白いうさぎ", "ホワイトラビット"], "Alice": ["アリス"],
                "Dinah": ["ダイナ(?!ー)", "ダイナー"]}),
    # 長い範囲（並列のパートに分かれる）：パートの間で訳語が揺れるかを確かめる（対策 A の効果）
    Case("alice3", "alice.epub", None, "小説（児童文学）。主な登場人物：Alice（少女）、the White Rabbit", 2,
         section_titles=["I: Down the Rabbit-Hole", "II: The Pool of Tears", "III: A Caucus-Race and a Long Tale"],
         terms={"White Rabbit": ["白ウサギ", "白いウサギ", "白兎", "白うさぎ", "白いうさぎ", "ホワイトラビット"], "Mouse": ["ネズミ", "ねずみ", "鼠"],
                "Dodo": ["ドードー", "ドド(?!ー)"], "Dinah": ["ダイナ(?!ー)", "ダイナー"],
                "Lory": ["ローリー", "インコ", "オウム"], "Duck": ["アヒル", "カモ"]}),
    Case("cis", "cis.pdf", None, "クラウドサービスの技術文書（Microsoft 365 のセキュリティ設定のベンチマーク）。", 1,
         section_titles=["Overview", "Appendix: Summary Table"],
         terms={"recommendation": ["推奨事項", "推奨設定", "勧告"],
                "benchmark": ["ベンチマーク"], "profile": ["プロファイル", "プロフィール"]}),
]
