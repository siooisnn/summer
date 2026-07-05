from __future__ import annotations

import argparse
import json

from .store import SummerStore


def main() -> None:
    parser = argparse.ArgumentParser(prog="summer")
    sub = parser.add_subparsers(dest="cmd", required=True)

    wake = sub.add_parser("wake")
    wake.add_argument("query", nargs="?", default="")

    search = sub.add_parser("search")
    search.add_argument("query")

    remember = sub.add_parser("remember")
    remember.add_argument("content")
    remember.add_argument("--layer", default="xiazhi", choices=["xiazhi", "xiaoshu", "rain", "sunny"])
    remember.add_argument("--title", default="")
    remember.add_argument("--source", default="manual")
    remember.add_argument("--weight", type=int, default=5)
    remember.add_argument("--due", default="")

    rain = sub.add_parser("rain")
    rain.add_argument("--include-closed", action="store_true")

    args = parser.parse_args()
    store = SummerStore()

    if args.cmd == "wake":
        print(store.wake(query=args.query))
    elif args.cmd == "search":
        for hit in store.search(args.query):
            print(f"[{hit.score}] {hit.source}\n{hit.text}\n")
    elif args.cmd == "remember":
        item = store.remember(
            args.content,
            layer=args.layer,
            title=args.title,
            source=args.source,
            weight=args.weight,
            due=args.due,
        )
        print(json.dumps(item, ensure_ascii=False, indent=2))
    elif args.cmd == "rain":
        print(json.dumps(store.rain_items(include_closed=args.include_closed), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
