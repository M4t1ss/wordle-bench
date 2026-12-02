#!/usr/bin/env python3
"""Generate wordle_jam/in/instances.json from wordle_ja's, swapping in the 4-mora word sets.

Sources (in/):
  - official_words_list.txt   game list (26,505 words, 4 mora each, 4-5 kana wide)
  - high-freq-targets.txt     50 targets
  - medium-freq-targets.txt   50 targets
  - low-freq-targets.txt      50 targets

Keeps the exact clemcore experiment structure (common_config, prompts,
lang_keywords) so runs are comparable to wordle_ja.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GAME_DIR = os.path.dirname(HERE)
JA_DIR = os.path.join(os.path.dirname(GAME_DIR), "wordle_ja")

SMALL0 = set("ぁぃぅぇぉゃゅょゎっ")


def count_mora(w: str) -> int:
    m = 0
    for ch in w:
        if ch in SMALL0:
            m += 0
        elif ch == "ー":
            m += 1
        elif "ぁ" <= ch <= "ん":
            m += 1
        elif ch in "ゝゞ":
            m += 1
    return m


def read_list(path):
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip()]


def main():
    src = os.path.join(JA_DIR, "in", "instances.json")
    with open(src, encoding="utf-8") as f:
        data = json.load(f)

    game_words = read_list(os.path.join(GAME_DIR, "in", "official_words_list.txt"))
    tiers = {
        "high_frequency": read_list(os.path.join(GAME_DIR, "in", "high-freq-targets.txt")),
        "medium_frequency": read_list(os.path.join(GAME_DIR, "in", "medium-freq-targets.txt")),
        "low_frequency": read_list(os.path.join(GAME_DIR, "in", "low-freq-targets.txt")),
    }

    # integrity checks
    assert len(game_words) == len(set(game_words)), "game list has duplicates"
    bad = [w for w in game_words if count_mora(w) != 4]
    assert not bad, f"game list non-4-mora words: {bad[:10]}"
    for t, ws in tiers.items():
        assert len(ws) == 50, f"{t} has {len(ws)} targets"
        bad = [w for w in ws if count_mora(w) != 4]
        assert not bad, f"{t} non-4-mora targets: {bad[:10]}"
        missing = [w for w in ws if w not in set(game_words)]
        assert not missing, f"{t} targets missing from game list: {missing[:10]}"

    # --- swap targets (keep wordle_ja's per-experiment game_id ordering convention) ---
    for exp in data["experiments"]:
        diff = exp["game_instances"][0]["target_word_difficulty"]
        assert diff in tiers, f"unexpected difficulty {diff}"
        for i, inst in enumerate(exp["game_instances"]):
            inst["target_word"] = tiers[diff][i]

    # --- lang_keywords: new word list + mora messaging ---
    for exp in data["experiments"]:
        cc = exp["common_config"]
        cc["max_word_length"] = 4  # interpreted as 4 MORA by wordle_jam's validator
        cc["n_turns"] = 8  # Japanese is harder than other languages: 8 attempts instead of 6
        lk = exp["lang_keywords"]
        lk["max_word_length"] = 4
        lk["official_words_list"] = game_words
        lk["official_recognized_words_file_url"] = ""  # lists now live in in/*.txt (no GitHub push yet)
        lk["error_prompt_text"]["INVALID_WORD_LENGTH"] = "推測はちょうど 4 モーラ（音節）である必要があります。"
        lk["error_prompt_text"]["OTHER_ERROR"] = "4モーラ（4つの音節）の日本語の単語を推測します。平仮名またはカタカナで書いてください。"
        lk["response_lenth"] = "推測のモーラ数（音節数）が4ではありません。"
        lk["response_letters"] = "推測する単語は 1 つで、平仮名またはカタカナ（長音のーと小文字を含む）で構成されている必要があります。"
        lk["guess_word_lang"] = "言葉"
        # guesser prompt: mora-based explanation
        exp["guesser_prompt"] = (
            "あなたは、単語を推測するのが大好きな言語の魔術師です。\n\n"
            "ワードルへようこそ！4モーラ（4つの音節）で構成される日本語を、8回以内に当ててください。\n"
            "「説明:」と「推測:」というタグを使用して、各推測に対する簡潔な説明を添えてください。\n"
            "推測は平仮名またはカタカナで書きます（長音の「ー」は1モーラです。小書きの「ゃゅょっ」など、"
            "別の音節と結合して発音される文字はモーラ数を増やしません）。\n\n"
            "例えば、推測した単語が「じょうほう」の場合、以下のように回答してください。\n"
            "説明: これは一般的な4モーラの日本語であり、まずはこの単語から推測を開始します。\n"
            "推測: じょうほう\n\n"
            "各推測の後、回答がモーラごとに検証され、その音が正しい位置にある場合緑色が示され、"
            "黄色の場合その音が正しいが位置が違うという意味をさし、誤りの場合は赤色が示されます。\n"
            "フィードバックは常にちょうど4つ（4モーラ）表示されます。\n\n"
            "例えば、目標が「そくさく」のときに「さくげん」を推測した場合のフィードバックは以下のようになります。\n"
            "推測フィードバック: さ<黄> く<緑> げ<赤> ん<赤>\n\n"
            "説明には、その推測フィードバックをどのように利用して次の推測に至ったかの詳細を含めてください。\n\n"
            "それでは始めましょう。"
        )

    out = os.path.join(GAME_DIR, "in", "instances.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)
    print(f"wrote {out} ({os.path.getsize(out)} bytes)")
    print(f"game words: {len(game_words)} | targets: " + ", ".join(f"{t}={len(ws)}" for t, ws in tiers.items()))


if __name__ == "__main__":
    sys.exit(main())
