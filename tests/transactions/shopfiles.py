"""A small repository and a helper to write files into it."""

import textwrap
from pathlib import Path

FILES = {
    "shop/__init__.py": "",
    "shop/pricing.py": "def total(net, qty=1):\n    return net * qty\n\n\ndef label(net):\n    return f'{total(net)} EUR'\n",
    "shop/orders.py": "def place(items):\n    return len(items)\n",
    "shop/stock.py": "def count(sku):\n    return len(sku)\n",
    "tests/test_pricing.py": "from shop.pricing import label, total\n\n\ndef test_total():\n    assert total(2, 3) == 6\n"
                             "\n\ndef test_label():\n    assert label(2) == '2 EUR'\n",
    "tests/test_stock.py": "from shop.stock import count\n\n\ndef test_count():\n    assert count('ab') == 2\n",
    "conftest.py": "",
}


def write(root, files):
    for path, text in files.items():
        p = root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text))


PRICING = FILES["shop/pricing.py"]
# A makes the currency mandatory and fixes every caller there is. B adds a caller of the old form.
A = {"shop/pricing.py": PRICING.replace("def total(net, qty=1):", "def total(net, qty, currency):")
     .replace("{total(net)}", "{total(net, 1, 'EUR')}"),
     "tests/test_pricing.py": FILES["tests/test_pricing.py"].replace("total(2, 3)", "total(2, 3, 'EUR')")}
B = {"shop/orders.py": "from shop.pricing import total\n\n\ndef place(items):\n    return total(len(items), 5)\n",
     "tests/test_orders.py": "from shop.orders import place\n\n\ndef test_place():\n    assert place([1, 2]) == 10\n"}
B_FIXED = {"shop/orders.py": B["shop/orders.py"].replace("5)", "5, 'EUR')")}
STOCK = {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"}


def edit(tx, files):
    write(Path(tx.worktree), files)


def start(ws, name, files=None, **kw):
    tx = ws.manager.register(name, f"Work of {name}", **kw)
    if files:
        edit(tx, files)
    return tx


def by_hand(ws, files, message="by hand", *git_args):
    """The user commits in the main checkout with plain Git."""
    write(ws.root, files)
    ws.git.run("add", "-A")
    ws.git.run("commit", "-qm", message, *git_args)
    return ws.git.head()


def on(ws, branch="main"):
    return ws.git.ls_tree(branch)


def unread(ws, tx):
    return ws.manager.notifications(tx.id)
