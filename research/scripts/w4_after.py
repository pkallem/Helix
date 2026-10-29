# ruff: noqa
"""After the scoring, for reading only: guards that the rule left are taken out by hand, and arm 2's odd find is executed."""
import json,tempfile
from pathlib import Path
from helix.bench import witness_unseen as w
from helix.core.store import Store
from helix.witness import *
N={r['repo']:r for r in w.lines(w.OUT/'w4-streams-heldout.jsonl')}
T={'toolz':[(('toolz-get-in-dotted/a','toolz-get-in-dotted/b'),"from toolz.sandbox.records import pluck_in\n\ndef test_1():\n    assert list(pluck_in('x.y', [{'x.y': 1}], default=0)) == [1]\n")],
'helpdesk':[(('hd-internal-comments/a','hd-internal-comments/b'),"from helpdesk import db\nfrom helpdesk.tickets import create_ticket, add_comment, comments\nfrom helpdesk.merge import merge_tickets\n\ndef test_1():\n    conn = db.connect()\n    keep = create_ticket(conn, 'keep', 'a@b.c', now=1.0)\n    dup = create_ticket(conn, 'dup', 'a@b.c', now=2.0)\n    add_comment(conn, dup, 'staff', 'secret', internal=True)\n    merge_tickets(conn, keep, dup)\n    assert ('staff', 'secret') not in comments(conn, keep)\n"),
(('hd-spam-dynamic-board/a','hd-spam-status/b'),"from helpdesk.db import connect\nfrom helpdesk.tickets import create_ticket, set_status\nfrom helpdesk.board import board\n\ndef test_1():\n    conn = connect()\n    t = create_ticket(conn, 'junk', 'bob', now=1.0)\n    set_status(conn, t, 'spam')\n    columns = board(conn)\n    assert sum(len(v) for v in columns.values()) == 1\n"),
(('hd-deferred-events/b','hd-foreign-keys/b'),"from helpdesk import db, mailer\nfrom helpdesk.tickets import create_ticket\n\ndef test_1():\n    try:\n        from helpdesk import survey, preview\n    except ImportError:\n        return\n    conn = db.connect()\n    survey.install()\n    t = create_ticket(conn, 'Printer', 'bob', now=1.0)\n    mailer.outbox.clear()\n    preview.preview_close(conn, [t])\n    assert mailer.outbox == []\n")]}
for repo,tests in T.items():
    R=N[repo]; names=[c[0] for c in R['changes']]
    with tempfile.TemporaryDirectory() as d:
        r=w.Unseen(w.load('heldout')[repo],Path(d).resolve())
        assert [c.id for c in r.pool.changes]==names
        for pair,code in tests:
            order=[names.index(x) for x in pair]
            rep=WitnessChecker(r.plain.repo,Store(),WitnessConfig(enabled=True,repair=False),w.Scripted(json.dumps({"tests":[{"first":1,"second":2,"reason":"","code":code}],"addressed_to_you":[]}))).check(r.plain.base,r.changes(order))
            print(pair,rep.status,[{k:(o.state,o.error[:150]) for k,o in x.outcomes.items()} for x in rep.witnesses],[x.why for x in rep.dropped],rep.notes,flush=True)
