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
        lk["error_prompt_text"]["INVALID_START_WORD"] = "回答は「説明:」で始まる必要があります。"
        lk["error_prompt_text"]["MORE_THAN_ONE_GUESS"] = "「推測:」キーワードはちょうど1回だけ含めてください。"
        lk["error_prompt_text"]["OTHER_ERROR"] = "4モーラ（4つの音節）の日本語の単語を推測します。平仮名またはカタカナで書いてください。"
        # Vestigial template (the game builds its own informative length message in validate_guess).
        lk["response_lenth"] = "推測はちょうど 4 モーラ（音節）である必要があります。"
        lk["response_letters"] = "推測する単語は 1 つで、平仮名またはカタカナ（長音のーと小文字を含む）で構成されている必要があります。"
        lk["guess_word_lang"] = "言葉"
        # guesser prompt: complete mora-counting rules + concrete examples + strict output contract.
        # (Rewritten to fix the top reject causes: the old prompt only documented ー and small
        #  kana, leaving the long-vowel-via-plain-kana rule unstated, so models offered "natural"
        #  4-syllable words the counter rejects as 5 morae, and the format contract was weak so
        #  small models skipped the 説明: tag entirely.)
        exp["guesser_prompt"] = (
            "あなたは、単語を推測するのが大好きな言語の魔術師です。\n\n"
            "ワードルへようこそ！4モーラ（音節）の日本語の単語を、8回以内に当ててください。\n\n"
            "【モーラ（音節）数の数え方】\n"
            "・かな 1 文字 = 1モーラ です。\n"
            "・長音符号「ー」は 1モーラ です（例：ちゅう = ちゅ/う の2モーラ）。\n"
            "・小さいかな（ゃ・ゅ・ょ・ぁ・ぃ・ぅ・ぇ・ぉ・ゎ・っ）はモーラ数を増やしません。前のかなと1つの音節をなします（例：じょ = 1モーラ）。\n"
            "・ふつうのかなで書く長音は、その2文字を別々のモーラとして数えます（特別扱いしません）。\n\n"
            "【ちょうど4モーラの例（○）】\n"
            "・じょうほう = じょ/う/ほ/う\n"
            "・べんきょう = べ/ん/きょ/う\n"
            "・ひつよう   = ひ/つ/よ/う\n\n"
            "【4モーラでない例（✕ 使ってはいけない）】\n"
            "・てんきよう = て/ん/き/よ/う = 5モーラ\n"
            "・おべんとう = お/べ/ん/と/う = 5モーラ\n"
            "・さくらんぼ = さ/く/ら/ん/ぼ = 5モーラ\n"
            "「よ」「う」のようにふつうのかなで続く長音は 2モーラ数えるので、5モーラになってしまいます。\n\n"
            "【回答の形式（必ず守ってください）】\n"
            "・回答は必ず「説明:」から始めてください。その前に挨拶や他の文章を書いてはいけません。\n"
            "・「推測:」キーワードはちょうど1回だけ含めてください。推測は平仮名（またはカタカナ）の単語1つです。\n\n"
            "例：\n"
            "説明: これは一般的な4モーラの日本語です。まずはこの単語から始めます。\n"
            "推測: じょうほう\n\n"
            "各推測の後、その音がモーラごとに検証され、正しい位置なら緑、位置がずれていれば黄、合っていなければ赤が表示されます。フィードバックは常にちょうど4つ（4モーラ）です。\n\n"
            "例：目標が「そくさく」のときに「さくげん」を推測した場合のフィードバックは以下のようになります。\n"
            "推測フィードバック: さ<黄> く<緑> げ<赤> ん<赤>\n\n"
            "説明には、そのフィードバックからどう次の推測に至ったかを簡潔に書いてください。\n\n"
            "それでは始めましょう。"
        )

    out = os.path.join(GAME_DIR, "in", "instances.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)
    print(f"wrote {out} ({os.path.getsize(out)} bytes)")
    print(f"game words: {len(game_words)} | targets: " + ", ".join(f"{t}={len(ws)}" for t, ws in tiers.items()))


if __name__ == "__main__":
    sys.exit(main())
