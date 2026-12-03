"""
Deterministic end-to-end test of the wordle_jam fixes.

Drives the REAL Wordle(DialogueGameMaster) master with canned model responses
(via clemcore's CustomResponseModel -> player._custom_response hook), no real LLM.

Verifies, for the code paths that had bugs:
  S1  greeting (no 説明:)  -> ParseError/INVALID_START_WORD : retry x3 then ABORT
                               (OLD code aborted after 1 request)
  S2  5-mora word (てんきよう) -> WordLengthError        : informative msg, retry x5 then ABORT
  S3  valid 4-mora words     -> normal rounds -> WIN
  S4  valid 4-mora misses    -> exceeds max_rounds -> LOSS
"""
import os, sys, copy, json, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
JAM = os.path.join(HERE, "wordle_jam")
sys.path.insert(0, JAM)  # so `from utils...` and `import master` resolve

from master import Wordle, WordGuesser, ParseError, WordLengthError, UnknownFiveLetterWordError, WordFormatError
from clemcore.clemgame.registry import GameSpec
from clemcore.backends import CustomResponseModel

INST = os.path.join(JAM, "in", "instances.json")
CJ = os.path.join(JAM, "clemgame.json")

# ---- load one experiment block (has common_config, lang_keywords, guesser_prompt) ----
data = json.load(open(INST))
EXP = copy.deepcopy(data["experiments"][0])  # high_frequency_words_no_clue_no_critic
LK = EXP["lang_keywords"]
EXPL = LK["explanation_lang"]   # 説明:
GUESS = LK["guess_lang"]        # 推測:
OFF = LK["official_words_list"]

def make_resp(expl, guess):
    return f"{EXPL} {expl}\n{GUESS} {guess}"

def mk_game_spec():
    spec = json.load(open(CJ))[0]
    return GameSpec(**spec, game_path=JAM)

def new_game(target_word, exp=None):
    master = Wordle(mk_game_spec(), exp or EXP, [CustomResponseModel()])
    master.setup(target_word=target_word, game_id=1, target_word_difficulty="high_frequency")
    return master

class CannedGuesser:
    """Wraps the master's WordGuesser to emit a controlled list of full responses."""
    def __init__(self, master, responses):
        q = list(responses)
        # replace the instance's _custom_response with a deterministic pop
        def _custom_response(_self, context):
            if not q:
                raise RuntimeError("CANNED EXHAUSTED")
            return q.pop(0)
        master.guesser._custom_response = _custom_response.__get__(master.guesser, type(master.guesser))

def drive(master, max_steps=30):
    """Run observe/step until done or max_steps; returns list of per-step state snapshots."""
    snap = []
    for i in range(max_steps):
        if not master._does_game_proceed():
            break
        player, context = master.observe()
        try:
            response = master.guesser(context)
        except RuntimeError as e:
            snap.append({"i": i, "error": str(e)})
            break
        done, info = master.step(response)
        s = master.state
        snap.append({
            "i": i, "sent": response.replace("\n", " | ")[:60],
            "round": master.current_round, "valid": s.valid_response,
            "aborted": s.aborted, "success": s.success, "failure": s.failure,
            "err": (s.error.key if s.error else None),
            "retries": s.reprompt_attempts,
            "done": bool(done),
        })
    return snap

def report(name, target, snap, expect):
    print(f"\n{'='*78}\n{name}   (target={target})")
    for s in snap:
        if "error" in s:
            print(f"  step {s['i']:>2}: {s['error']}"); continue
        print(f"  step {s['i']:>2}: round={s['round']} valid={s['valid']} abort={s['aborted']} "
              f"win={s['success']} loss={s['failure']} err={s['err']} retries={s['retries']} done={s['done']}"
              f"  | sent={s['sent']!r}")
    last = master_final(snap)
    ok = expect(last)
    print(f"  ==> {expect.__name__}: {'PASS ✅' if ok else 'FAIL ❌'}   "
          f"(final step: abort={last.get('aborted')} win={last.get('success')} loss={last.get('failure')} "
          f"| {len(snap)} model requests in episode)")
    return ok

def master_final(snap):
    return snap[-1] if snap else {}

# ---------------------------------------------------------------------------
# Scenarios
def run():
    results = {}

    # ---- S1: greeting (no 説明:)  x4 -> abort after budget(3) ----
    m = new_game("ひつよう")
    greet = "こんにちは！ワードルを始めましょう。"
    CannedGuesser(m, [greet] * 6)
    snap = drive(m)
    results["S1"] = report("S1  greeting -> ParseError retries then abort", "ひつよう", snap,
        lambda s: s.get("aborted") is True and s.get("success") is False and len(snap) >= 4)
    print(f"  [trace] {len(snap)} requests before done; abort reason chain = {[s['err'] for s in snap]}")

    # ---- S2: 5-mora word (てんきよう) x6 -> informative len error, abort after budget(5) ----
    m = new_game("ひつよう")
    five = make_resp("天気のよう", "てんきよう")
    CannedGuesser(m, [five] * 8)
    snap = drive(m)
    results["S2"] = report("S2  5-mora word -> informative length error then abort", "ひつよう", snap,
        lambda s: s.get("aborted") is True and all(x["err"] == "INVALID_WORD_LENGTH" for x in snap if "err" in x and x["err"]))
    # capture the actual reprompt text to prove it is informative
    rep = m.context_for_player.get("Player 1", {}).get("content", "")
    print(f"  [reprompt shown to model]: {rep!r}")

    # ---- S3: valid 4-mora words -> win ----
    m = new_game("ひつよう")
    CannedGuesser(m, [
        make_resp("まずは情報", "じょうほう"),
        make_resp("勉強かな", "べんきょう"),
        make_resp("必要なもの", "ひつよう"),   # == target -> win
    ])
    snap = drive(m)
    results["S3"] = report("S3  valid 4-mora words -> WIN", "ひつよう", snap,
        lambda s: s.get("success") is True and s.get("aborted") is False)

    # ---- S4: valid 4-mora misses -> loss after max_rounds ----
    m = new_game("へんこう")   # 4-mora target; we never hit it
    CannedGuesser(m, [
        make_resp("a","じょうほう"), make_resp("b","べんきょう"), make_resp("c","ひつよう"),
        make_resp("d","そうたい"), make_resp("e","さくせん"), make_resp("f","ていげん"),
        make_resp("g","きろく"), make_resp("h","しゅくだい"), make_resp("i","しゅぎょう"),
        make_resp("j","しんぶん"),
    ])
    snap = drive(m)
    results["S4"] = report("S4  valid 4-mora misses -> LOSS after max_rounds", "へんこう", snap,
        lambda s: s.get("failure") is True and s.get("aborted") is False)

    results["S5"] = run_s5()

    print(f"\n{'='*78}\nSUMMARY: " + "  ".join(f"{k}={'PASS' if v else 'FAIL'}" for k, v in results.items()))
    return results

def run_s5():
    """S5: 4-mora word NOT in official list (こうしう — the E4B neologism from the real run) repeated
    -> dynamic word error naming the actual word, retry x10 budget, then abort."""
    m = new_game("ひつよう")
    CannedGuesser(m, [make_resp("リストにない単語", "こうしう")] * 13)
    snap = drive(m)
    rep = m.context_for_player.get("Player 1", {}).get("content", "")
    print(f"\n{'='*78}\nS5  4-mora word not in list -> dynamic word error then abort   (target=ひつよう)")
    for s in snap:
        print(f"  step {s['i']:>2}: round={s['round']} valid={s['valid']} abort={s['aborted']} "
              f"err={s['err']} retries={s['retries']} done={s['done']}")
    ok = (snap[-1].get("aborted") is True
          and all(x["err"] == "NOT_VALID_WORD_FOR_GAME" for x in snap if x.get("err"))
          and len(snap) == 11
          and "こうしう" in rep and "単語リストにありません" in rep)
    print(f"  ==> {'PASS ✅' if ok else 'FAIL ❌'}   ({len(snap)} requests; final err={snap[-1].get('err')})")
    print(f"  [reprompt shown to model]: {rep[:220]!r}")
    return ok

if __name__ == "__main__":
    try:
        run()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
