#!/usr/bin/env python3
"""Dictionary-based Wordle solver for all multilingual wordle-bench variants.

Strategy (as specified):
  1. First guess: random word from the full valid list whose units (letters;
     mora tiles for jam) are all distinct -> maximizes information gain.
  2. Subsequent guesses: narrow the full valid list to candidates consistent
     with every feedback seen so far (exact game feedback semantics, the
     same multiset algorithm as utils/guessvalidator.py), then pick a random
     candidate.
  3. Game ends on win, or after n_turns (abort).

Second strategy (--strategy info), "info-front":
  1. Probe phase: while the candidate set is still large and at least two
     guesses remain after this one, play the word (from the full valid list)
     that covers the most still-ambiguous units — classic letter-coverage
     heuristic: value(g) = sum over positions of (number of candidates with
     that unit at that position) + 0.4 * (total occurrences of that unit in
     the candidate set), counting each unit at most once per word.
  2. Commit phase: once the candidate set has shrunk to <= COMMIT_T words
     (or <= 2 guesses remain), stop probing and guess candidates directly.
  The probe decisions are memoized per (board width, feedback-code history),
  so the expensive part (scoring the pool against a large candidate set) is
  computed once per distinct trajectory prefix, not once per game.

The valid list is the union of `official_words_list` and every benchmark
answer word (answers must be guessable — this is normal).

Also reports the theoretical upper bound: fraction of games where the true
answer becomes the UNIQUE candidate within n_turns (a perfect solver that
always names the last remaining candidate on time would solve exactly these).

Usage:
  python3 dict_solver.py [--seeds N] [variant ...]
"""
import importlib.util
import json, os, random, sys, time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import numpy as np

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

VARIANTS = ["wordle", "wordle_de", "wordle_es", "wordle_et", "wordle_fr",
            "wordle_jam", "wordle_lt", "wordle_lv", "wordle_pt"]
DISPLAY = {"wordle": "EN", "wordle_de": "DE", "wordle_es": "ES", "wordle_et": "ET",
           "wordle_fr": "FR", "wordle_jam": "JA(4mo/8g)",
           "wordle_lt": "LT", "wordle_lv": "LV", "wordle_pt": "PT"}
BASE_SEED = 20261205
COMMIT_T = 10  # info strategy: play candidates once the set is this small


# ---------- exact feedback, mirrors utils/guessvalidator.py ----------
def feedback_units(target_units, guess_units):
    """Same multiset algorithm as GuessValidator, on generic unit lists.

    Greens first, then yellows without overcounting. A guess shorter than
    the target leaves trailing positions red; longer guesses truncate —
    matching the game's behavior for variable-width jam tiles.
    """
    L = len(target_units)
    res = [0] * L
    avail = list(target_units)
    for i in range(L):
        if i < len(guess_units) and guess_units[i] == target_units[i]:
            res[i] = 1
            avail[i] = None
    for i in range(L):
        if res[i] == 1 or i >= len(guess_units):
            continue
        if guess_units[i] in avail:
            res[i] = 2
            avail[avail.index(guess_units[i])] = None
    return res


def load_validator(v):
    """Load the variant's real GuessValidator module (reference for checks)."""
    gv_path = os.path.join(BASE, v, "utils", "guessvalidator.py")
    spec = importlib.util.spec_from_file_location(f"gv_{v}", gv_path)
    gv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gv)
    return gv


def load_variant(v, merge_answers=True):
    d = json.load(open(os.path.join(BASE, v, "in", "instances.json")))
    exp0 = d["experiments"][0]
    lk = exp0["lang_keywords"]
    cc = exp0["common_config"]
    words = list(lk["official_words_list"])
    if merge_answers:
        # answers must be valid, guessable words: merge answer words in
        seen = set(words)
        added = []
        for exp in d["experiments"]:
            for g in exp["game_instances"]:
                t = g["target_word"]
                if t not in seen:
                    seen.add(t)
                    added.append(t)
        words = words + added
    n_turns = int(cc["n_turns"])
    is_jam = (v == "wordle_jam")
    if is_jam:
        sys.path.insert(0, os.path.join(BASE, "wordle_jam"))
        from utils.mora import to_mora_tiles, count_mora
        units = [to_mora_tiles(w) for w in words]
        bad = [w for w in words if count_mora(w) != 4]
        if bad:
            raise RuntimeError(f"{v}: {len(bad)} words not 4-mora")
    else:
        units = words
    key = [tuple(u) for u in units]
    # unit-id arrays for the info strategy (numpy): uids is 0-padded to Lmax
    Lmax = max(len(k) for k in key)
    u2i = {u: i + 1 for i, u in enumerate(sorted({u for k in key for u in k}))}
    n_units = len(u2i) + 1
    uids = np.zeros((len(key), Lmax), dtype=np.int64)
    for gi, k in enumerate(key):
        for i, u in enumerate(k):
            uids[gi, i] = u2i[u]
    is_first = np.zeros((len(key), Lmax), dtype=np.int8)
    for gi in range(len(key)):
        seen = set()
        for i, u in enumerate(key[gi]):
            if u not in seen:
                is_first[gi, i] = 1
                seen.add(u)
    return dict(words=words, key=key, n_turns=n_turns, experiments=d["experiments"],
                is_jam=is_jam, lk=lk, n_merged=len(words) - len(lk["official_words_list"]),
                U=uids, is_first=is_first, n_units=n_units)


def ref_check(v, data, rng, n=300):
    """Verify my feedback matches the variant's real GuessValidator."""
    if v in ("wordle_ja", "wordle_jam") and "jaconv" not in sys.modules:
        import types
        jc = types.ModuleType("jaconv")
        jc.kata2hira = lambda s: s  # list words are already normalized
        sys.modules["jaconv"] = jc
    gv = load_validator(v)
    words, lk = data["words"], data["lk"]
    checked = 0
    for _ in range(n):
        t = rng.choice(words)
        g = rng.choice(words)
        if data["is_jam"]:
            # jam: validate(g) — mora-based, colors 緑/黄/赤 hardcoded
            ref = gv.GuessValidator(t).validate(g)
        elif v == "wordle_ja":
            # ja: validate(g, target_word="") — 2nd arg is the WORD, not lk;
            # character-based, colors 緑/黄/赤 hardcoded. The game rejects
            # off-length guesses, so mismatched pairs never reach the validator.
            if len(g) != len(t):
                continue
            ref = gv.GuessValidator(t).validate(g)
        else:
            # alphabetic variants: validate(g, words) — 2nd arg is the lk dict
            ref = gv.GuessValidator(t).validate(g, lk)
        toks = ref.replace("  ", " ").split(" ")
        colors = [tok.split("<")[1].split(">")[0] if "<" in tok and ">" in tok else tok
                  for tok in toks]
        if v in ("wordle_ja", "wordle_jam"):
            gcol, ycol = "緑", "黄"
        else:
            gcol, ycol = lk["response_green"], lk["response_yellow"]
        tcol = [1 if c == gcol else (2 if c == ycol else 0) for c in colors]
        if data["is_jam"]:
            from utils.mora import to_mora_tiles
            t_tiles = list(to_mora_tiles(t))
            mine = [1] * len(t_tiles) if g == t else feedback_units(t_tiles, list(to_mora_tiles(g)))
        else:
            mine = [1] * len(t) if g == t else feedback_units(list(t), list(g))
        if tcol != mine:
            raise AssertionError(f"feedback mismatch {v}: {t!r} vs {g!r}: ref={tcol} mine={mine}")
        checked += 1
    return checked


def simulate(data, targets, rng, pool):
    """Simulate all targets. targets: list of (target_word, tier, target_index).

    Candidate narrowing uses the EXACT game feedback (multiset), so it is
    correct even for jam's variable-width mora tiles.
    """
    words = data["words"]
    key = data["key"]
    n_turns = data["n_turns"]
    results = []
    total = len(targets)
    t0 = time.time()
    for idx, (target, tier, ti) in enumerate(targets):
        cand = set(range(len(words)))
        tkey = key[ti]
        L = len(tkey)  # board width (jam: 4 or 5 tiles, variable per target)
        red_excl = [set() for _ in range(L)]
        turn = 0
        outcome = "abort"
        last_cand = len(cand)
        while turn < n_turns:
            if len(cand) == 1:
                guess_i = next(iter(cand))
            elif turn == 0:
                guess_i = rng.choice(pool)
            else:
                guess_i = rng.choice(list(cand))
            turn += 1
            gkey = key[guess_i]
            if gkey == tkey:
                outcome = "win"
                break
            fb = feedback_units(tkey, gkey)
            for i in range(L):
                if i < len(gkey) and fb[i] == 0:
                    red_excl[i].add(gkey[i])
            newcand = set()
            for ci in cand:
                if ci == guess_i:
                    continue
                ku = key[ci]
                ok = (len(ku) == L)
                if ok:
                    for i in range(L):
                        if fb[i] == 1:
                            if ku[i] != tkey[i]:
                                ok = False
                                break
                        elif ku[i] in red_excl[i]:
                            ok = False
                            break
                if ok and any(fb[i] != 1 for i in range(L)):
                    # exact multiset check — identical to the game validator
                    if feedback_units(ku, gkey) != fb:
                        ok = False
                if ok:
                    newcand.add(ci)
            cand = newcand
            last_cand = len(cand)
            if not cand:
                outcome = "bug"
                break
        results.append(dict(target=target, tier=tier, outcome=outcome,
                            turns=turn, last_cand=last_cand))
        if (idx + 1) % 50 == 0:
            print(f"    {idx+1}/{total} done ({time.time()-t0:.1f}s)", file=sys.stderr)
    return results


# module-level, set by load_variant (info strategy helpers)
WIDTH = None
n_units_global = 0


def _probe_score(U, is_first, fvec, L, cand_mask):
    """Classic letter-coverage heuristic, restricted to the CURRENT candidates.

    fvec[u] = number of surviving candidates containing unit u anywhere;
    value(g) = sum of fvec[u] over the DISTINCT units of g (a word repeating
    an important clue letter at two positions does not get double credit).
    The probe is always a member of the candidate set, so it eliminates at
    least itself — the set strictly shrinks on every probe (no re-guess
    loops), and the probe doubles as a win attempt.
    """
    units = U[:, :L]  # (n, L), 0-padded
    contrib = np.take(fvec, units)  # (n, L)
    value = (is_first[:, :L].astype(np.float64) * contrib).sum(axis=1)
    ok = cand_mask & (WIDTH == L)
    value = np.where(ok, value, -1.0)
    return int(np.argmax(value))


def _info_decide(cand_count, turn, n_turns):
    """'single' | 'commit' | 'probe'.

    Commit rule: when the survivor count is <= the remaining guesses, playing
    candidates in order must win within the budget, so stop probing. Otherwise
    one more coverage probe is worth more than an uncertain commit.
    """
    if cand_count <= 1:
        return "single"
    if cand_count <= n_turns - turn:
        return "commit"
    return "probe"


def simulate_info(data, targets, rng):
    """Info-front simulation: probe with coverage-maximizing candidates while
    the set is larger than the remaining budget, then commit to candidates."""
    key = data["key"]
    words = data["words"]
    n_turns = data["n_turns"]
    U = data["U"]            # (n, Lmax) unit ids, 0-padded
    is_first = data["is_first"]
    n = len(key)
    results = []
    total = len(targets)
    t0 = time.time()
    for idx, (target, tier, ti) in enumerate(targets):
        cand = np.ones(n, dtype=bool)
        tkey = key[ti]
        L = len(tkey)
        turn = 0
        outcome = "abort"
        last_cand = n
        while turn < n_turns:
            mode = _info_decide(cand.sum(), turn, n_turns)
            if mode == "single":
                gi = int(np.argmax(cand.astype(int)))
            elif mode == "commit":
                rows = np.flatnonzero(cand)
                gi = int(rows[rng.randrange(len(rows))])
            else:
                # f(u): surviving candidates containing unit u, at each position
                rows = np.flatnonzero(cand & (WIDTH == L))
                fvec = np.zeros(n_units_global)
                for i in range(L):
                    fvec += np.bincount(U[rows, i], minlength=n_units_global)
                gi = _probe_score(U, is_first, fvec, L, cand)
            turn += 1
            gkey = key[gi]
            if gkey == tkey:
                outcome = "win"
                break
            fb = feedback_units(tkey, gkey)
            newcand = np.zeros(n, dtype=bool)
            # vectorized width prefilter, exact multiset check per survivor
            for ci in np.flatnonzero(cand & (WIDTH == L)):
                if ci == gi:
                    continue
                if feedback_units(key[ci], gkey) == fb:
                    newcand[ci] = True
            cand = newcand
            last_cand = int(cand.sum())
            if not cand.any():
                outcome = "bug"
                break
        results.append(dict(target=target, tier=tier, outcome=outcome,
                            turns=turn, last_cand=last_cand))
        if (idx + 1) % 50 == 0:
            print(f"    {idx+1}/{total} done ({time.time()-t0:.1f}s)", file=sys.stderr)
    return results


def run_variant_once(v, seed, strategy="random"):
    """Single-seed run; returns compact per-seed summary + per-game outcomes."""
    data = load_variant(v)
    rng = random.Random(f"{seed}-{v}-{strategy}")
    idx_of = {w: i for i, w in enumerate(data["words"])}
    targets = []
    for exp in data["experiments"]:
        tier = exp["name"].split("_frequency")[0]  # high/medium/low
        for g in exp["game_instances"]:
            targets.append((g["target_word"], tier, idx_of[g["target_word"]]))
    if strategy == "info":
        global WIDTH, n_units_global
        WIDTH = np.array([len(k) for k in data["key"]], dtype=np.int64)
        n_units_global = data["n_units"]
        res = simulate_info(data, targets, rng)
    else:
        pool = [i for i, k in enumerate(data["key"]) if len(set(k)) == len(k)]
        res = simulate(data, targets, rng, pool)
    n = len(res)
    wins = [r for r in res if r["outcome"] == "win"]
    avg_turns = sum(r["turns"] for r in wins) / max(1, len(wins))
    dist = Counter(r["turns"] for r in wins)
    identifiable = len(wins) + sum(1 for r in res if r["outcome"] != "win" and r["last_cand"] == 1)
    per_tier = {}
    for t in ("high", "medium", "low"):
        tr = [r for r in res if r["tier"] == t]
        tw = [r for r in tr if r["outcome"] == "win"]
        per_tier[t] = dict(wins=len(tw), n=len(tr), win_rate=100.0 * len(tw) / max(1, len(tr)))
    return dict(seed=seed, n=n, n_words=len(data["words"]), n_merged=data["n_merged"],
                n_turns=data["n_turns"], n_pool=len([k for k in data["key"] if len(set(k)) == len(k)]),
                strategy=strategy, wins=len(wins),
                win_rate=100.0 * len(wins) / n,
                avg_turns_wins=avg_turns,
                dist={str(k): int(vv) for k, vv in dist.items()},
                identifiable=identifiable, ident_rate=100.0 * identifiable / n,
                per_tier=per_tier, results=res)


def _worker(args):
    v, seed, strategy = args
    return v, run_variant_once(v, seed, strategy)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("variants", nargs="*", default=VARIANTS)
    ap.add_argument("--seeds", type=int, default=100)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--out", default=None,
                    help="output path (default: dict_solver_results_<strategy>.json)")
    ap.add_argument("--strategy", choices=["random", "info"], default="random",
                    help="random: distinct-letter opener + random from survivors; "
                         "info: coverage-probe phase, then commit to candidates")
    ap.add_argument("--save-per-seed", action="store_true",
                    help="include full per-game outcomes for every seed (big file)")
    a = ap.parse_args()
    variants = a.variants
    if a.out is None:
        a.out = os.path.join(BASE, f"dict_solver_results_{a.strategy}.json")
    if a.workers == 0:
        a.workers = min(os.cpu_count() or 1, a.seeds)

    # reference checks (once per variant, in the main process)
    for v in variants:
        data = load_variant(v)
        checked = ref_check(v, data, random.Random(f"{BASE_SEED}-ref-{v}"))
        print(f"  {v}: feedback verified against real GuessValidator on {checked} pairs "
              f"(words={len(data['words'])}, merged={data['n_merged']})", file=sys.stderr)

    jobs = [(v, BASE_SEED + s, a.strategy) for v in variants for s in range(a.seeds)]
    print(f"running {len(jobs)} seed-games ({len(variants)} variants x {a.seeds} seeds, "
          f"{a.workers} workers, strategy={a.strategy}) ...", file=sys.stderr)
    t0 = time.time()
    per_seed = {}
    done = 0
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for v, r in ex.map(_worker, jobs, chunksize=1):
            per_seed.setdefault(v, []).append(r)
            done += 1
            if done % 20 == 0:
                print(f"  {done}/{len(jobs)} seed-games done ({time.time()-t0:.0f}s)",
                      file=sys.stderr)

    # aggregate
    import statistics as st
    summary = {}
    for v in variants:
        runs = sorted(per_seed[v], key=lambda r: r["seed"])
        n_seeds = len(runs)
        win = [r["win_rate"] for r in runs]
        ident = [r["ident_rate"] for r in runs]
        atw = [r["avg_turns_wins"] for r in runs]
        dist_tot = Counter()
        for r in runs:
            for k, vv in r["dist"].items():
                dist_tot[int(k)] += vv
        tot_wins = sum(dist_tot.values())
        summary[v] = dict(
            display=DISPLAY[v], n=runs[0]["n"], n_words=runs[0]["n_words"],
            n_merged=runs[0]["n_merged"], n_turns=runs[0]["n_turns"],
            n_pool=runs[0]["n_pool"], n_seeds=n_seeds,
            win_rate_mean=st.mean(win), win_rate_std=st.pstdev(win),
            win_rate_min=min(win), win_rate_max=max(win),
            ident_rate_mean=st.mean(ident), ident_rate_std=st.pstdev(ident),
            ident_rate_max=max(ident),
            avg_turns_wins_mean=st.mean(atw),
            avg_turns_wins_std=st.pstdev(atw),
            dist={str(k): dist_tot.get(k, 0) for k in range(1, runs[0]["n_turns"] + 1)},
            dist_frac={str(k): (100.0 * dist_tot.get(k, 0) / max(1, tot_wins))
                        for k in range(1, runs[0]["n_turns"] + 1)},
            per_tier_mean={t: dict(
                win_rate_mean=st.mean(r["per_tier"][t]["win_rate"] for r in runs),
                win_rate_std=st.pstdev(r["per_tier"][t]["win_rate"] for r in runs),
                n=runs[0]["per_tier"][t]["n"]) for t in ("high", "medium", "low")},
            per_seed=[{k: r[k] for k in ("seed", "wins", "win_rate", "avg_turns_wins",
                                         "identifiable", "ident_rate")} for r in runs],
        )
        if a.save_per_seed:
            summary[v]["per_seed_games"] = {r["seed"]: r["results"] for r in runs}

    # summary table
    print()
    hdr = f"{'lang':10s} {'words':>7s} {'g':>3s} {'seeds':>5s} {'win%':>13s} {'ident%':>13s} {'avgT':>9s}"
    print(hdr)
    for v in variants:
        s = summary[v]
        cells = " ".join(f"{s['dist_frac'][str(i)]:6.1f}" for i in range(1, s["n_turns"] + 1))
        print(f"{s['display']:10s} {s['n_words']:7d} {s['n']:3d} {s['n_seeds']:5d} "
              f"{s['win_rate_mean']:6.1f}±{s['win_rate_std']:<4.1f} "
              f"{s['ident_rate_mean']:6.1f}±{s['ident_rate_std']:<4.1f} "
              f"{s['avg_turns_wins_mean']:4.2f}±{s['avg_turns_wins_std']:<3.2f}  [{cells}]")
    print()
    print("per-tier win% (mean±std):")
    for v in variants:
        s = summary[v]
        print(f"  {s['display']:10s} " + "  ".join(
            f"{t}: {s['per_tier_mean'][t]['win_rate_mean']:.1f}±{s['per_tier_mean'][t]['win_rate_std']:.1f}"
            for t in ("high", "medium", "low")))

    dest = a.out
    strat_desc = ("coverage-probe front (maximize still-ambiguous unit coverage; commit "
                  "to candidates once <=10 remain or <=2 guesses left)"
                  if a.strategy == "info" else
                  "random all-distinct first guess; narrow full valid list by "
                  "exact multiset feedback; random guess from narrowed list")
    json.dump({"generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "base_seed": BASE_SEED,
               "n_seeds": a.seeds, "strategy": a.strategy, "strategy_desc": strat_desc,
               "note": "valid list = official_words_list + benchmark answer words (merged)",
               "summary": summary},
              open(dest, "w"), ensure_ascii=False, indent=1)
    print(f"\nsaved -> {dest} ({time.time()-t0:.0f}s total)", file=sys.stderr)


if __name__ == "__main__":
    main()
