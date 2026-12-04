"""Mora-aware validation for wordle_jam (4-mora Japanese Wordle).

A 4-mora word can be 4 or 5 kana wide (e.g. えいきょう = 4 mora, 5 tiles:
え/い/きょ/う). We decompose any hiragana string into its morae (tiles),
so the game board is always exactly 4 tiles, and green/yellow/red feedback
works on whole morae instead of individual characters.

Mora rules (agreed with the user, 2026-12-02):
  - normal hiragana ぁ-ん        : 1 mora
  - long vowel mark ー           : 1 mora
  - dependent smalls ゃゅょ and the 0-mora set ゃゅょっぁぃぅぇぉゎ : 0 mora
    (they bind to an adjacent full kana and do not add a mora)
  - itaku (repetition marks) ゝゞ : 1 mora (rare; stand alone as a tile)
"""

SMALL_ZERO = set("ぁぃぅぇぉゃゅょゎっ")
DEP_SMALL = set("ゃゅょ")


def count_mora(word: str) -> int:
    """Number of morae in a hiragana (optionally katakana-converted) word."""
    m = 0
    for ch in word:
        if ch in SMALL_ZERO:
            m += 0
        elif ch == "ー":
            m += 1
        elif "ぁ" <= ch <= "ん":
            m += 1
        elif ch in "ゝゞ":
            m += 1
    return m


def to_mora_tiles(word: str):
    """Decompose a hiragana word into a list of mora tiles.

    Each tile is a 1- or 2-character string representing one mora:
      - 'きょ'  (small-vowel cluster)
      - 'っぴ'  (sokuon + following full kana)
      - 'ー'    (long vowel, its own tile)
      - 'さ'    (plain kana)
    len(to_mora_tiles(w)) == count_mora(w) for all words in the word list.
    """
    tiles = []
    i = 0
    n = len(word)
    while i < n:
        c = word[i]
        nxt = word[i + 1] if i + 1 < n else ""
        if c in DEP_SMALL and tiles:
            # ゃゅょ bind to the preceding full kana (e.g. きょ)
            tiles[-1] += c
            i += 1
        elif c == "っ" and nxt and nxt not in SMALL_ZERO and nxt != "ー":
            # sokuon binds to the FOLLOWING full kana (e.g. っぴ)
            tiles.append(c + nxt)
            i += 2
        elif c in ("ぁ", "ぃ", "ぅ", "ぇ", "ぉ", "ゎ") and nxt in DEP_SMALL and tiles:
            # small vowel + yoon small = one combined mora (e.g. ふぁ + ん? no: ふぁん)
            # handle e.g. めぇ, ふぁ, then following ぁ/ん separately
            tiles.append(c + nxt)
            i += 2
        elif c in ("ぁ", "ぃ", "ぅ", "ぇ", "ぉ", "ゎ") and tiles:
            # standalone small vowel binds to the preceding kana (e.g. ふぁ)
            tiles[-1] += c
            i += 1
        else:
            tiles.append(c)
            i += 1
    return tiles


def normalize_guess(guess: str) -> str:
    """Katakana -> hiragana, strip whitespace, lowercase any latin."""
    import jaconv
    return jaconv.kata2hira(guess).strip()
