# Wordle — Japanese 4-Mora (wordle_jam)

A **4-mora** (4-syllable) word-guessing game for evaluating language models, run with the [clemcore framework](https://github.com/clp-research/clemcore).

A provisional variant of [`wordle_ja`](../wordle_ja): instead of 5 *kana* (characters), targets are 4 *mora* (音節). For native speakers, "a 4-syllable word" is the natural constraint — e.g. `じょうほう` (information), `えいきょう` (influence), `ちゅうしん` (center) are all 4 mora even though they have 5 characters. **Not yet published to GitHub.**

## Game

The LLM plays as the guesser. A 4-mora hiragana target word is selected, and the model has **eight attempts** to guess it (4-mora words are harder than the 5-letter alphabetic versions). After each guess, the model receives feedback **per mora tile** (the board is always 4 tiles wide, even when the word is 5 characters):

- 🟩 Green — correct mora in the correct position
- 🟨 Yellow — correct mora in the wrong position
- ⬜ Red — mora not in the target word

Mora tiles group 1–2 characters: small-vowel clusters (`きょ`, `ちゅ`), sokuon pairs (`っぴ`), and the long-vowel mark `ー` (which counts as one full mora).

The model must respond in a structured format, providing both an explanation of its reasoning and its next guess.

## What This Evaluates

- **Script comprehension** — can the model generate valid hiragana/katakana at the right syllable count?
- **Syllable counting** — the model must internalize that `ゃゅょっ` bind to neighbours (0 mora) while `ー` is a full mora.
- **Feedback utilisation** — does the model effectively use positional mora feedback?
- **Speed** — how few guesses does it take to solve the word?

## Dataset

- **150 target words** (50 high / 50 medium / 50 low frequency) — all exactly 4 mora, chosen by frequency from the corpus+dictionary 4-mora list.
- **26,505-word game list** of valid 4-mora guesses (`in/official_words_list.txt`).
- Targets and game list live in `in/*.txt`; `scripts/build_instances.py` regenerates `in/instances.json` (structure copied from `wordle_ja`, `max_word_length` = 4 **mora**).

Word list source: `actually-all-corpora-frequencies` Japanese corpus + JMdict + EDICT, filtered to exactly 4 mora (see workspace notes `ja-4mora/`).

## Metrics

| Metric | Range | Description |
|--------|-------|-------------|
| Success | binary | Word guessed within 8 attempts |
| Aborted | binary | Game ended due to repeated rule violations |
| Speed | 0–100 | Fewer guesses → higher score |
| Closeness | 0–20 per turn | How effectively feedback is used per turn (5×green + 3×yellow over 4 tiles) |
| Repetition | count | How often the model repeats a guess |
| Strategy | per turn | Quality of mora-elimination strategy |

## Differences from wordle_ja

| | wordle_ja | wordle_jam |
|---|---|---|
| Constraint | 5 characters (kana) | 4 mora |
| Board width | 5 tiles | 4 tiles (1–2 chars per tile) |
| Target width | always 5 chars | 4 or 5 chars (rarely more in game list) |
| Validation | `len(guess) == 5` | `count_mora(guess) == 4` |
| Game list | 302,976 words | 26,505 words |

## Registration (run host)

Add to the run host's `game_registry.json` (template: `game_registry.json.template`):

```json
{
  "game_name": "wordle_jam",
  "game_path": "<repo>/wordle_jam",
  "description": "A 4-mora word-guessing game",
  "main_game": "wordle_jam",
  "player": "single",
  "image": "none",
  "languages": ["ja"],
  "benchmark": ["2.0"]
}
```
