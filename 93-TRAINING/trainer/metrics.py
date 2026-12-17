"""Summary of a training, read from its metrics.json in the store.

  python -m trainer.metrics            # one line: speed, where the time goes, last success
  python -m trainer.metrics --csv      # every iteration, for a plot
"""
import argparse
import csv
import statistics as st
import sys

from .store import get_json, open_store


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", action="store_true", help="print every iteration as CSV")
    ap.add_argument("--skip", type=int, default=3, help="first iterations left out of the medians (start-up)")
    args = ap.parse_args()

    rows = get_json(open_store(), "metrics.json")
    if not rows:
        raise SystemExit("no metrics yet in this STORE")
    if args.csv:
        w = csv.DictWriter(sys.stdout, fieldnames=list(rows[-1]), extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        return
    body = rows[args.skip:] or rows
    last = rows[-1]
    print(
        f"actors={st.median(r['actors'] for r in body):.0f} "
        f"steps/s={st.median(r['steps_per_s'] for r in body):.0f} "
        f"wait_s={st.median(r['wait_s'] for r in body):.2f} "
        f"train_s={st.median(r['train_s'] for r in body):.2f} "
        f"steps={last['env_steps']} version={last['version']} wall_s={last['wall_s']:.0f} "
        f"success={last['success_rate']}"
    )


if __name__ == "__main__":
    main()
