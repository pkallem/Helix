#!/usr/bin/env python3
"""Make a small shop with two branches that are fine alone and wrong together.

    python examples/clash/setup.py /tmp/clash-demo
    helix -C /tmp/clash-demo clash agent-1 agent-2 --ai
"""

import subprocess
import sys
from pathlib import Path

START = {
    "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    "shop/__init__.py": "",
    "shop/prices.py": '''\
PRICES = {"pen": 2.50, "mug": 12.00, "lamp": 89.00}


def price(item):
    return PRICES[item]
''',
    "shop/cart.py": '''\
from shop.prices import price


def total(items):
    return sum(price(item) for item in items)


def receipt(items):
    return f"Total: ${total(items):.2f}"
''',
    "tests/test_cart.py": '''\
from shop.cart import receipt


def test_receipt():
    assert receipt(["pen", "mug"]) == "Total: $14.50"
''',
}

# Floats are a poor way to store money, so agent 1 moves to whole cents and updates everything that exists.
CENTS = {
    "shop/prices.py": '''\
PRICES = {"pen": 250, "mug": 1200, "lamp": 8900}


def price(item):
    """In cents, because floats cannot hold money exactly."""
    return PRICES[item]
''',
    "shop/cart.py": '''\
from shop.prices import price


def total(items):
    """In cents."""
    return sum(price(item) for item in items)


def receipt(items):
    return f"Total: ${total(items) / 100:.2f}"
''',
}

# Agent 2 adds a feature on top of the prices it can see, and tests it with one order.
SHIPPING = {
    "shop/shipping.py": '''\
from shop.cart import total

FREE_FROM = 50


def shipping(items):
    """Orders of $50 or more ship free. Everything else costs $5."""
    return 0 if total(items) >= FREE_FROM else 5
''',
    "tests/test_shipping.py": '''\
from shop.shipping import shipping


def test_large_orders_ship_free():
    assert shipping(["lamp"]) == 0
''',
}


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "clash-demo")
    if root.exists():
        sys.exit(f"{root} exists already; choose another directory")
    root.mkdir(parents=True)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=demo", "-c", "user.email=demo@example.com", "-c", "commit.gpgsign=false", *args],
                       cwd=root, check=True, stdout=subprocess.DEVNULL)  # fmt: skip

    def commit(files, message):
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git("add", "-A")
        git("commit", "-qm", message)

    git("init", "-q", "-b", "main")
    commit(START, "A small shop")
    git("checkout", "-qb", "agent-1")
    commit(CENTS, "Store prices in cents")
    git("checkout", "-q", "main")
    git("checkout", "-qb", "agent-2")
    commit(SHIPPING, "Free shipping from $50")
    git("checkout", "-q", "main")
    print(f"Made {root} with the branches agent-1 and agent-2")


if __name__ == "__main__":
    main()
