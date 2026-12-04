try:
    from utils.mora import normalize_guess, to_mora_tiles
except ImportError:  # direct script execution (utils/ on path)
    from mora import normalize_guess, to_mora_tiles


class GuessValidator:
    """Mora-based guess validation for wordle_jam.

    Feedback is computed on 4 MORA tiles (each 1-2 characters), not raw
    characters, so variable-width words (e.g. えいきょう = え/い/きょ/う)
    still produce exactly 4 feedback entries.
    """

    def __init__(self, target_word):
        self.target_word = target_word

    def get_target_word(self):
        return self.target_word

    def validate(self, guessed_word, target_word=""):
        """
        Compare the guessed word with the target word, mora by mora.
        Return the feedback string with the color per mora tile

        green - correct mora in correct position
        yellow - correct mora in wrong position
        red - mora not in the target word
        """
        guessed_word = normalize_guess(guessed_word)

        if not target_word:
            target_word = self.target_word

        # Check if the input word is the target word
        if guessed_word == target_word:
            response = " ".join(t + "<緑>" for t in to_mora_tiles(guessed_word))
            return response

        guess_tiles = to_mora_tiles(guessed_word)
        target_tiles = to_mora_tiles(target_word)

        result = ["⬜"] * len(target_tiles)
        target_list = list(target_tiles)
        # Step 1: Mark greens (🟩) and track available morae in the target
        for i in range(len(target_tiles)):
            if i < len(guess_tiles) and guess_tiles[i] == target_list[i]:
                result[i] = "🟩"
                target_list[i] = None  # Mark as used to prevent duplicate processing

        # Step 2: Mark yellows (🟨), ensuring we don't overcount morae
        for i in range(len(target_tiles)):
            if result[i] == "🟩" or i >= len(guess_tiles):
                continue  # Skip already marked greens / missing positions
            if guess_tiles[i] in target_list:  # Check if mora is available in the target
                result[i] = "🟨"
                target_list[target_list.index(guess_tiles[i])] = None  # Mark as used to avoid overmarking

        # Prepare the response
        response = ""
        for i in range(len(target_tiles)):
            tile = guess_tiles[i] if i < len(guess_tiles) else "□"
            if result[i] == "🟩":
                response += tile + "<緑> "
            elif result[i] == "🟨":
                response += tile + "<黄> "
            else:
                response += tile + "<赤> "
        return response.strip()


if __name__ == "__main__":
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    # (target, guess) — all 4-mora; widths vary (4 or 5 kana)
    tests = [('じょうほう', 'じょうほう'),    # exact hit
             ('じょうほう', 'ちゅうごく'),    # shared う/ほ? ちゅ う ご く -> う yellow, ちゅ red, ご red, く red
             ('えいきょう', 'ちゅうしん'),    # 5-kana vs 5-kana
             ('えいきょう', 'けんきゅう'),    # きゅ shared (pos), う shared
             ('さーびす', 'さーびす'),        # long-vowel tiles
             ('ひつよう', 'ひつじょう'),      # ひつ green, よ/う vs じ/ょう
             ('あっちゅうま', 'あっかんべぇ')] # 7-kana vs 6-kana 4-mora words

    for target_word, guessed_word in tests:
        guess = GuessValidator(target_word)
        print(f"目標: {target_word}, 推測: {guessed_word}, 結果: {guess.validate(guessed_word)}")
