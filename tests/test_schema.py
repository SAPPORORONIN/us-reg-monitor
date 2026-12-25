"""Every event the adapters produce must satisfy schema/event.schema.json (checked with a small stdlib validator)."""
import json
import re
import unittest
from pathlib import Path

from monitor.adapters import cpsc_recall, federal_register
from monitor.config import load_scope
from monitor.store import Store
from monitor.util import today

from .helpers import FakeHttp, TempEnv, fr_routes, fr_search_row, recall_routes

SCHEMA = json.loads((Path(__file__).resolve().parent.parent / "schema" / "event.schema.json").read_text())
TYPES = {"string": str, "array": list, "object": dict, "boolean": bool, "null": type(None), "integer": int}


def check(ev: dict) -> list[str]:
    errs = [f"missing {k}" for k in SCHEMA["required"] if k not in ev]
    for k, spec in SCHEMA["properties"].items():
        if k not in ev:
            continue
        v = ev[k]
        t = spec.get("type")
        if t:
            ts = t if isinstance(t, list) else [t]
            if not any(isinstance(v, TYPES[x]) and not (x != "boolean" and isinstance(v, bool)) for x in ts):
                errs.append(f"{k}: type {type(v).__name__} not in {ts}")
        if "enum" in spec and v not in spec["enum"]:
            errs.append(f"{k}: {v} not in enum")
        if "const" in spec and v != spec["const"]:
            errs.append(f"{k}: != {spec['const']}")
        if "pattern" in spec and isinstance(v, str) and not re.search(spec["pattern"], v):
            errs.append(f"{k}: {v!r} does not match pattern")
        if k == "categories":
            errs += [f"category {c}" for c in v if c not in spec["items"]["enum"]]
        if k == "dates":
            for dk, dv in v.items():
                if dv is not None and not (isinstance(dv, dict) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", dv.get("value", "")) and dv.get("from")):
                    errs.append(f"dates.{dk} malformed: {dv}")
    return errs


class Schema(unittest.TestCase):
    def test_fr_and_recall_events_match_schema(self):
        scope = load_scope()
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            rows = lambda p: [fr_search_row(n) for n in ("2026-23435", "2026-15628", "2026-19065", "2026-14822")] \
                if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else []
            evs = federal_register.run(scope, store, FakeHttp(fr_routes(rows)), today(), "r").events
            evs += cpsc_recall.run(scope, store, FakeHttp(recall_routes()), today(), "r").events
            self.assertGreater(len(evs), 50)
            for ev in evs:
                self.assertEqual(check(ev), [], ev["event_id"])


if __name__ == "__main__":
    unittest.main()
