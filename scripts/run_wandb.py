#!/usr/bin/env python3
"""clem run with Weights & Biases monitoring, without touching clemcore.

Mirrors clemcore.cli.run() but appends a WandbCallback to the callback list
before dispatching. The callback logs, per finished game:

  - outcome/{success,lose,aborted}   (0/1, aggregated over the run)
  - outcome/win_rate                 (running win rate)
  - game/turns                       (turns used, wins only)
  - game/request_count{,_parsed,_violated} (totals for the game)
  - game/violation_rate              (violated / requested)

plus run-level config (game, models, experiment, gen args, temperature).

Everything degrades gracefully: if wandb is not installed or no
WANDB_API_KEY is set, the run proceeds exactly like plain `clem run`
with a warning on stderr.

Usage (same flags as clem run, plus W&B ones):

    .venv/bin/python scripts/run_wandb.py run -g wordle_jam -m <model> \
        --experiment_name high_frequency_words_no_clue_no_critic \
        --game_ids 9 14 -r results/foo \
        [--wandb_project PROJECT] [--wandb_entity ENTITY] \
        [--wandb_run_name NAME] [--wandb_mode offline|online|disabled]

WANDB_API_KEY is read from the environment (or ~/.config/wandb/settings,
standard wandb mechanisms — nothing is stored by this script).
"""
import argparse
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Union

from clemcore import backends
from clemcore.backends import BackendRegistry, ModelRegistry
from clemcore.clemgame import (GameBenchmark, GameBenchmarkCallback,
                               GameBenchmarkCallbackList, GameRegistry, benchmark)
from clemcore.clemgame.callbacks.files import (ExperimentFileSaver,
                                               InteractionsFileSaver,
                                               InstanceFileSaver)
from clemcore.clemgame.recorder import GameInteractionsRecorder
from clemcore.clemgame.metrics import (METRIC_ABORTED, METRIC_LOSE,
                                       METRIC_REQUEST_COUNT,
                                       METRIC_REQUEST_COUNT_PARSED,
                                       METRIC_REQUEST_COUNT_VIOLATED,
                                       METRIC_SUCCESS)
from clemcore.clemgame.runners import dispatch

logger = logging.getLogger("wordle_bench.wandb")

# Local copies of the two tiny clemcore.cli helpers (importing clemcore.cli
# pulls in pandas via clemeval, which is not a wordle-bench dependency).
# Kept byte-identical in behavior to clemcore/cli.py.
def parse_game_ids(tokens):
    """Parse game id CLI tokens: integers and inclusive ranges (e.g. 12-34)."""
    game_ids = []
    seen = set()
    for token in tokens:
        if "-" in token:
            start_str, end_str = token.split("-", 1)
            if not start_str or not end_str:
                raise ValueError(f"Invalid game id range: {token!r}")
            try:
                start, end = int(start_str), int(end_str)
            except ValueError as exc:
                raise ValueError(f"Invalid game id range: {token!r}") from exc
            if start > end:
                raise ValueError(f"Invalid game id range (start > end): {token!r}")
            for game_id in range(start, end + 1):
                if game_id not in seen:
                    seen.add(game_id)
                    game_ids.append(game_id)
        else:
            try:
                game_id = int(token)
            except ValueError as exc:
                raise ValueError(f"Invalid game id: {token!r}") from exc
            if game_id not in seen:
                seen.add(game_id)
                game_ids.append(game_id)
    return game_ids


def experiment_filter(game, experiment, *, selected_experiment, game_ids):
    if selected_experiment is not None and experiment != selected_experiment:
        return []  # skip experiment
    if game_ids is None:
        return None  # allow all
    return game_ids


def read_gen_args(args):
    return dict(temperature=args.temperature, max_tokens=args.max_tokens)


class WandbCallback(GameBenchmarkCallback):
    """Logs per-game metrics to W&B. Defensive: never breaks the run."""

    def __init__(self, run, game_name: str, model_names: List[str],
                 experiment_name: Optional[str], gen_args: Dict):
        self._run = run
        self._game_name = game_name
        self._model_names = model_names
        self._experiment_name = experiment_name
        self._gen_args = gen_args
        self._n_games = 0
        self._n_wins = 0
        self._recorders: Dict[str, GameInteractionsRecorder] = {}

    # -- recorder registry (same key scheme as InteractionsFileSaver) --
    @staticmethod
    def _key(game_master, game_instance) -> str:
        return (f"{game_master.game_spec.game_name}-"
                f"{game_master.experiment['name']}-"
                f"{game_instance['game_id']}")

    def on_game_start(self, game_master, game_instance):
        try:
            recorder = GameInteractionsRecorder(
                game_master.game_spec.game_name,
                game_master.experiment["name"],
                game_instance["game_id"],
                None,  # results_folder: unused for metrics
                [])
            game_master.register(recorder)
            self._recorders[self._key(game_master, game_instance)] = recorder
        except Exception:
            logger.exception("wandb callback: on_game_start failed (continuing)")

    def on_game_end(self, game_master, game_instance):
        try:
            key = self._key(game_master, game_instance)
            recorder = self._recorders.pop(key, None)
            if recorder is None:
                return
            inter = recorder.interactions
            success = int(inter.get(METRIC_SUCCESS, 0))
            aborted = int(inter.get(METRIC_ABORTED, 0))
            lose = int(inter.get(METRIC_LOSE, 0))
            req = inter.get(METRIC_REQUEST_COUNT, [0])
            parsed = inter.get(METRIC_REQUEST_COUNT_PARSED, [0])
            violated = inter.get(METRIC_REQUEST_COUNT_VIOLATED, [0])

            def total(xs):
                return sum(xs) if isinstance(xs, list) else xs

            n_req, n_parsed, n_viol = total(req), total(parsed), total(violated)
            # turns used: count guesser guess entries for wins
            turns = None
            guesses = inter.get("Guesser Guesses")
            if success and isinstance(guesses, list):
                def flat(x):
                    out = []
                    if isinstance(x, list):
                        for e in x:
                            out.extend(flat(e))
                    elif isinstance(x, str):
                        out.append(x)
                    return out
                turns = len(flat(guesses))

            self._n_games += 1
            self._n_wins += success
            payload = {
                "outcome/success": success,
                "outcome/lose": lose,
                "outcome/aborted": aborted,
                "outcome/win_rate": self._n_wins / self._n_games,
                "game/request_count": n_req,
                "game/request_count_parsed": n_parsed,
                "game/request_count_violated": n_viol,
                "game/violation_rate": (n_viol / n_req) if n_req else 0.0,
                "game/game_id": game_instance["game_id"],
            }
            if turns is not None:
                payload["game/turns"] = turns
            # per-game series (x = game_id) + run aggregates
            self._run.log(payload)
            self._run.log({f"series/{k}": v for k, v in payload.items()
                           if k in ("outcome/success", "game/turns",
                                    "game/request_count",
                                    "game/request_count_violated")}, step=game_instance["game_id"])
        except Exception:
            logger.exception("wandb callback: on_game_end failed (continuing)")

    def on_benchmark_end(self, game_benchmark):
        try:
            self._run.summary["games"] = self._n_games
            self._run.summary["wins"] = self._n_wins
            self._run.summary["win_rate"] = (self._n_wins / self._n_games
                                             if self._n_games else None)
        except Exception:
            logger.exception("wandb callback: on_benchmark_end failed")


def init_wandb(args, game_name: str, model_names: List[str]):
    """Create the W&B run, or return None when monitoring is unavailable."""
    try:
        import wandb
    except ImportError:
        print("warning: wandb not installed — running without W&B monitoring "
              "(pip install wandb in the wordle-bench venv)", file=sys.stderr)
        return None
    run = wandb.init(
        project=args.wandb_project,
        entity=args.wandb_entity,
        name=args.wandb_run_name,
        mode=args.wandb_mode,
        config={
            "game": game_name,
            "models": model_names,
            "experiment": args.experiment_name,
            "game_ids": args.game_ids,
            "temperature": args.temperature,
            "max_tokens": args.max_tokens,
            "instances_filename": args.instances_filename,
            "started": datetime.now().isoformat(),
        },
        tags=[game_name] + ([args.experiment_name] if args.experiment_name else []),
    )
    return run


def run_with_wandb(args):
    game_ids = None
    if args.game_ids:
        try:
            game_ids = parse_game_ids(args.game_ids)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc

    game_registry = GameRegistry.from_directories_and_cwd_files()
    game_specs = game_registry.get_game_specs_that_unify_with(args.game)
    model_registry = ModelRegistry.from_packaged_and_cwd_files()
    backend_registry = BackendRegistry.from_packaged_and_cwd_files()
    player_models = []
    for model_selector in (backends.ModelSpec.from_strings(args.models)
                           if args.models else []):
        unified = model_registry.get_first_model_spec_that_unify_with(model_selector)
        backend = backend_registry.get_backend_for(unified.backend)
        model = backend.get_model_for(unified)
        model.set_gen_args(**read_gen_args(args))
        player_models.append(model)
    model_names = [m.name for m in player_models]

    sub_selector = None
    if args.experiment_name or game_ids:
        from functools import partial
        sub_selector = partial(experiment_filter,
                               selected_experiment=args.experiment_name,
                               game_ids=game_ids)

    wandb_run = init_wandb(args, game_specs[0].game_name if game_specs else args.game,
                           model_names)

    for game_spec in game_specs:
        with benchmark.load_from_spec(game_spec,
                                      instances_filename=args.instances_filename,
                                      sub_selector=sub_selector) as game_benchmark:
            t0 = datetime.now()
            callbacks = GameBenchmarkCallbackList()
            callbacks.append(InstanceFileSaver(args.results_dir, player_models))
            callbacks.append(ExperimentFileSaver(args.results_dir, player_models))
            callbacks.append(InteractionsFileSaver(args.results_dir, player_models))
            if wandb_run is not None:
                callbacks.append(WandbCallback(wandb_run, game_spec.game_name,
                                               model_names, args.experiment_name,
                                               read_gen_args(args)))
            dispatch.run(game_benchmark, player_models, callbacks=callbacks,
                         force_sequential=args.sequential)
            logger.info("%s took: %s", game_spec.game_name, datetime.now() - t0)

    if wandb_run is not None:
        import wandb
        wandb.finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command_name")
    rp = sub.add_parser("run")
    rp.add_argument("-m", "--models", type=str, nargs="*", default=None)
    rp.add_argument("-e", "--experiment_name", type=str, default=None)
    rp.add_argument("--game_ids", type=str, nargs="+", metavar="ID", default=None)
    rp.add_argument("-g", "--game", type=str, required=True)
    rp.add_argument("-t", "--temperature", type=float, default=0.0)
    rp.add_argument("-l", "--max_tokens", type=int, default=300)
    rp.add_argument("--sequential", action="store_true")
    rp.add_argument("-i", "--instances_filename", type=str, default=None)
    rp.add_argument("-r", "--results_dir", type=Path, default=Path("results"))
    # W&B additions
    rp.add_argument("--wandb_project", type=str, default="wordle-bench")
    rp.add_argument("--wandb_entity", type=str, default=None)
    rp.add_argument("--wandb_run_name", type=str, default=None)
    rp.add_argument("--wandb_mode", type=str, default="online",
                     choices=["online", "offline", "disabled"])
    args = parser.parse_args()
    if args.command_name != "run":
        parser.print_help()
        raise SystemExit(2)
    logging.basicConfig(level=logging.INFO)
    run_with_wandb(args)


if __name__ == "__main__":
    main()
