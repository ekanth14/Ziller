"""Run one learning review from the command line (the dashboard runs it every hour by itself).

    python -m cryptoscope.learning            # score new decisions, re-learn, publish lessons.json
    python -m cryptoscope.learning --status   # print the lessons in force without running a review
"""
import argparse
import sys

from cryptoscope.learning.agent import LearningAgent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--status", action="store_true", help="show the current lessons only")
    args = ap.parse_args(argv)
    agent = LearningAgent()
    if not args.status:
        print(agent.run_once(progress=lambda t: print("  " + t, flush=True)))
    st = agent.status()
    s = st["summary"]["all"]
    if s.get("n"):
        print(f"{s['n']} decisions scored: average {s['mean'] * 100:+.3f}% per trade, win rate {s['win_rate']:.0%}")
    for lesson in st["lessons"]:
        print(f"  {lesson['status']:8} {lesson['text']}  (n {lesson['n']}, avg {lesson['mean'] * 100:+.2f}%, q {lesson.get('q', 1):.3f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
