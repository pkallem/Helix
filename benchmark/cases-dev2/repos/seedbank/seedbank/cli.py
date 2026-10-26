import argparse
import sys

from .store import Store


def cmd_list(store, args):
    for row in sorted(store.rows, key=lambda r: r["name"]):
        print(f"{row['name']}\t{row['packets']}\t{row['year']}")


def cmd_add(store, args):
    store.add(args.name, args.packets, args.year)


def cmd_take(store, args):
    left = store.take(args.name, args.packets)
    print(f"{left} left")


def build_parser():
    parser = argparse.ArgumentParser(prog="seedbank")
    parser.add_argument("--file", default="seeds.csv")
    sub = parser.add_subparsers(required=True)

    p = sub.add_parser("take", help="take packets out of the drawer")
    p.add_argument("name")
    p.add_argument("packets", type=int, nargs="?", default=1)
    p.set_defaults(run=cmd_take)

    p = sub.add_parser("add", help="put packets in the drawer")
    p.add_argument("name")
    p.add_argument("packets", type=int)
    p.add_argument("year", type=int)
    p.set_defaults(run=cmd_add)

    p = sub.add_parser("list", help="show what is in the drawer")
    p.set_defaults(run=cmd_list)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    store = Store(args.file)
    try:
        args.run(store, args)
    except (LookupError, ValueError) as error:
        print(f"seedbank: {error}", file=sys.stderr)
        return 1
    store.save()
    return 0


if __name__ == "__main__":
    sys.exit(main())
