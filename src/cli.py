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
    search.add_argument("--layers", nargs="*", default=[])
    search.add_argument("--limit", type=int, default=8)

    edit = sub.add_parser("edit")
    edit.add_argument("action", choices=["add", "update", "delete"])
    edit.add_argument("layer", choices=["lixia", "xiaoman", "mangzhong", "xiazhi", "xiaoshu", "rain", "ferry", "sea"])
    edit.add_argument("content", nargs="?", default=None)
    edit.add_argument("--id", dest="item_id", default="")
    edit.add_argument("--title", default=None)
    edit.add_argument("--source", default="manual")
    edit.add_argument("--weight", type=int, default=None)
    edit.add_argument("--due", default=None)
    edit.add_argument("--status", default=None)
    edit.add_argument("--ttl-hours", type=int, default=None)

    read = sub.add_parser("read")
    read.add_argument("--layers", nargs="*", default=[])
    read.add_argument("--all", action="store_true")
    read.add_argument("--ref", default="")
    read.add_argument("--id", dest="item_id", default="")
    read.add_argument("--date", default="")
    read.add_argument("--include-closed", action="store_true")
    read.add_argument("--limit", type=int, default=50)

    daily_review = sub.add_parser("daily-review")
    daily_review.add_argument("date")
    daily_review.add_argument("content")

    args = parser.parse_args()
    store = SummerStore()

    if args.cmd == "wake":
        print(store.wake(query=args.query))
    elif args.cmd == "search":
        result = store.search(args.query, layers=args.layers or None, limit=args.limit)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.cmd == "edit":
        result = store.edit(
            action=args.action,
            layer=args.layer,
            item_id=args.item_id,
            content=args.content,
            title=args.title,
            source=args.source,
            weight=args.weight,
            due=args.due,
            status=args.status,
            ttl_hours=args.ttl_hours,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.cmd == "read":
        result = store.read(
            layers=args.layers or None,
            all_layers=args.all,
            ref=args.ref,
            item_id=args.item_id,
            date_value=args.date,
            include_closed=args.include_closed,
            limit=args.limit,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.cmd == "daily-review":
        print(json.dumps(store.review_day(args.date, args.content), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
