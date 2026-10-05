from genome_kit import edge, edges, prov

APP = {
    "package.json": '{"name": "root", "dependencies": {"express": "^4.0.0"}, "devDependencies": {"jest": "29"}, "scripts": {"build": "tsc", "ci": "npm run build && jest"}}',
    "tsconfig.json": '{\n // c\n "compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["src/lib/*"],}}\n}',
    "packages/ui/package.json": '{"name": "@acme/ui", "main": "dist/index.js"}',
    "packages/ui/src/index.ts": "export const color = 'red';\nexport function paint(c: string): void {}\n",
    "src/lib/money.ts": """
        export const RATE = 0.2;
        export interface Item { price: number; qty?: number; label(x: string): string }
        export type Id = string | number;
        export enum Kind { A = 'a', B }
        /** Totals. */
        export function total(items: Item[], discount = 0, ...rest: number[]): number {
          if (!items.length) throw new RangeError('empty');
          return items.map((it) => it.price).reduce((a, b) => a + b, 0) * RATE;
        }
        export default class Cart {
          static size = 1;
          private items: Item[] = [];
          constructor(private store: Store, public name: string) {}
          add(i: Item): this { this.store.saveItem(i); return this; }
          get count(): number { return this.items.length; }
          #hidden() {}
          handler = (e: Item) => { this.add(e); };
        }
        export class Store { saveItem(i: Item) { return i; } }
        class Local extends Store {}
        const secret = 1;
    """,
    "src/lib/index.ts": "export { total as sum, default as Cart } from './money';\nexport * from './money';\nexport * as money from './money.js';\n",
    "src/app.tsx": """
        import React from 'react';
        import { sum, Cart, Store, money } from '@lib/index';
        import type { Item } from './lib/money';
        import { paint } from '@acme/ui';
        const { API_URL } = process.env;
        export const App = ({ items }: { items: Item[] }) => {
          const cart = new Cart(new Store(), 'x');
          const onClick = () => { cart.add(items[0]); };
          paint('x');
          return <Panel title="t"><b onClick={onClick}>{sum(items)}</b>{money.total([])}</Panel>;
        };
        function Panel(props: { title: string }) { return process.env.THEME; }
        export async function load(id: string) {
          const r = await fetch(`${API_URL}/api/items/${id}`, { method: 'DELETE' });
          return r;
        }
    """,
    "src/server.js": """
        const express = require('express');
        const routes = require('./routes');
        const { find } = require('./db');
        const app = express();
        app.use('/api', routes);
        app.get('/health', (req, res) => { find(1); });
        module.exports = { app, start() { return 1; } };
    """,
    "src/routes.js": """
        const { Router } = require('express');
        const db = require('./db');
        const router = Router();
        function remove(req, res) { db.find(req.params.id); }
        router.delete('/items/:id', remove);
        router.route('/items').get(remove);
        module.exports = router;
    """,
    "src/db.js": "exports.find = function (id) { return id; };\nconst x = 1;\n",
    "src/money.test.ts": """
        import { total } from './lib/money';
        describe('money', () => {
          let s: Store;
          test('adds', () => { expect(total([])).toBe(0); expect(1).toBe(1); });
          it('uses store', async () => { s.saveItem(1); });
        });
    """,
}
M, A = "src/lib/money.ts::", "src/app.tsx::"


def test_symbols(repo):
    s = repo.commit(APP)
    assert not s.errors, s.errors
    t = s.nodes[M + "total"]
    assert [(p.name, p.annotation, p.required, p.kind) for p in t.signature.params] == [
        ("items", "Item[]", True, "positional"), ("discount", None, False, "positional"), ("rest", "number[]", False, "vararg")]  # fmt: skip
    assert t.signature.returns == "number" and t.signature.raises == ["RangeError"] and t.doc == "Totals." and t.is_public
    assert s.nodes[M + "Item"].fields == {"price": "number", "qty?": "number", "label": "(x: string): string"}
    assert s.nodes[M + "Item"].kind.value == "type"
    assert s.nodes[M + "Id"].value == "string | number"
    assert s.nodes[M + "Kind"].fields == {"A": '"a"', "B": "#1"}
    assert s.nodes[M + "RATE"].value == "0.2"
    cart = s.nodes[M + "Cart"]
    assert cart.is_public and cart.fields == {"size": "", "name": "string"}
    assert not s.nodes[M + "Cart.#hidden"].is_public and not s.nodes[M + "Local"].is_public and not s.nodes[M + "secret"].is_public
    assert s.nodes[M + "Cart.count"].attrs["property"] and s.nodes[M + "Cart.handler"].kind.value == "method"
    assert s.nodes[A + "load"].signature.is_async and s.nodes[A + "App"].attrs["component"]
    x = s.nodes["src/money.test.ts::money > adds"]
    assert x.kind.value == "test" and x.attrs["assertions"] == 2


def test_resolution(repo):
    s = repo.commit(APP)
    for src, dst, kind in [
        (A + "App", M + "total", "calls"),  # tsconfig path, renamed re-export
        (A + "App", M + "Cart", "calls"),
        (A + "App", M + "Cart.constructor", "calls"),
        (A + "App.onClick", M + "Cart.add", "calls"),
        (A + "App", A + "Panel", "calls"),  # JSX
        (A + "App", A + "App.onClick", "references"),
        (A + "App", M + "Item", "uses_type"),
        (A + "App", "packages/ui/src/index.ts::paint", "calls"),  # workspace package, source over dist
        (M + "Cart.add", M + "Store.saveItem", "calls"),  # parameter property
        (M + "Cart.handler", M + "Cart.add", "calls"),
        (M + "Local", M + "Store", "inherits"),
        (M + "total", M + "RATE", "references"),
        ("src/server.js", "src/db.js::find", "calls"),
        ("src/routes.js::remove", "src/db.js::find", "calls"),
        ("src/lib/index.ts", M + "total", "exports"),
        ("src/money.test.ts::money > adds", M + "total", "tests"),
    ]:
        assert prov(s, src, dst, kind) == "resolver", (src, dst)
    assert edge(s, A + "App", A + "Panel", "calls").attrs["calls"][0]["kwargs"] == ["title"]
    assert any("price" in e.attrs.get("members", []) for e in edges(s, "references", M + "total", M + "Item"))


def test_endpoints_requests_config(repo):
    s = repo.commit(APP)
    assert {i for i in s.nodes if i.startswith("endpoint:")} == {"endpoint:GET /health", "endpoint:DELETE /api/items/{id}", "endpoint:GET /api/items"}
    edge(s, "src/routes.js::remove", "endpoint:DELETE /api/items/{id}", "handles")
    assert prov(s, A + "load", "endpoint:DELETE /api/items/{id}", "requests") == "heuristic"
    edge(s, A + "Panel", "config:THEME", "reads_config")
    edge(s, "src/app.tsx", "config:API_URL", "reads_config")
    edge(s, "package.json", "package:express", "depends_on")
    edge(s, "src/server.js", "package:express", "imports")
    edge(s, "package.json::scripts.ci", "package.json::scripts.build", "depends_on")
    assert repo.engine.tests_for(s, [M + "RATE"]) == ["src/money.test.ts"]


def test_formatting_does_not_change_hashes(repo):
    a = repo.commit({"a.ts": "export const f = (x: number) => { return {a: 'q', b: [1,2]}; };\nexport interface I { a: string; b: number }\nexport const g = x => x + 1;\n"})
    b = repo.commit({"a.ts": '/* c */\nexport const f = (\n  x: number,\n) => {\n  // note\n  return { a: "q", b: [1, 2,] }\n}\nexport interface I {\n  b: number,\n  a: string,\n}\nexport const g = (x) => x + 1\n'})
    assert repo.engine.diff(a, b).changes == []
    c = repo.commit({"a.ts": (repo.root / "a.ts").read_text().replace("[1, 2,]", "[1, , 2]")})
    assert [x.kind.value for x in repo.engine.diff(b, c).changes] == ["body"]


def test_export_type_star(repo):
    s = repo.commit({"a.ts": "export type * from './b';\n", "b.ts": "export interface T { x: number }\n", "c.ts": "import type { T } from './a';\nexport const f = (t: T) => t.x;\n"})
    assert not s.errors
    assert prov(s, "c.ts::f", "b.ts::T", "uses_type") == "resolver"


def test_next_routes_and_default_exports(repo):
    s = repo.commit({
        "web/app/(shop)/orders/[id]/route.ts": "export async function GET(req: Request) { return 1 }\nexport const POST = async () => 2;\n",
        "web/a.ts": "import thing from './b';\nimport cfg from './c';\nexport const go = () => thing(cfg.port);\n",
        "web/b.ts": "export default function () { return 1 }\n", "web/c.ts": "export default { port: 1 };\n",
    })  # fmt: skip
    assert "endpoint:GET /orders/{id}" in s.nodes and "endpoint:POST /orders/{id}" in s.nodes
    assert prov(s, "web/a.ts::go", "web/b.ts::default", "calls") == "resolver"
    assert prov(s, "web/a.ts::go", "web/c.ts::default", "references") == "resolver"
