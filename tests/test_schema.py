"""Every event the adapters produce must satisfy schema/event.schema.json (checked with a small stdlib validator)."""
import json
import re
import unittest
from pathlib import Path

from monitor.adapters import ecfr, federal_register
from monitor.config import load_scope
from monitor.store import Store
from monitor.util import today

from .helpers import ECFR_FULL, FakeHttp, TempEnv, ecfr_routes, fr_routes, fr_search_row, scope_with_canary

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
    def test_fr_and_ecfr_events_match_schema(self):
        scope = load_scope()
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            rows = lambda p: [fr_search_row(n) for n in ("2026-23435", "2026-15628", "2026-19065", "2026-14822")] \
                if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else []
            evs = federal_register.run(scope, store, FakeHttp(fr_routes(rows)), today(), "r").events
        # eCFR: a baseline run on 2026-11-17, then the 2026-11-18 version of 16 CFR 1263.3 (pending amendment note)
        with TempEnv("2026-11-17T12:00:00Z") as tmp:
            env, store = TempEnv.current, Store(tmp)
            base = ecfr.run(scope_with_canary("2024-01-01"), store,
                            FakeHttp(ecfr_routes("2026-11-17", ECFR_FULL, up_to_date_as_of="2026-11-15")), today(), "e0")
            self.assertTrue(base.ok, base.problems)
            env.set_now("2026-11-20T12:00:00Z")
            evs += ecfr.run(scope, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2026-11-19")),
                            today(), "e1").events
            self.assertGreaterEqual(len(evs), 4)
            self.assertIn("ecfr", {e["source"]["adapter"] for e in evs})
            for ev in evs:
                self.assertEqual(check(ev), [], ev["event_id"])


    def test_a_recall_event_is_rejected(self):
        """召回已于 2026-12-25 移出本仓库，数据也删了（JAX 定案）：误写的召回事件要被 schema 拦下。"""
        base = {"schema_version": "1.0", "event_id": "cpsc-recall:27147/published", "record_id": "cpsc-recall:27147",
                "event_type": "recall.published", "severity": "P1",
                "source": {"adapter": "cpsc_recall", "native_id": "27147", "fetched_at": "2026-12-25T00:00:00Z"},
                "jurisdiction": "US-federal", "agency": ["CPSC"], "title": "x", "dates": {}, "cfr_refs": [], "docket_ids": [],
                "official_urls": {}, "content_fingerprint": "sha256:x", "categories": [],
                "relevance": {"tier": None, "rules_fired": [], "explanation": ""}, "related": [], "backfill": False,
                "first_seen_at": "2026-12-25T00:00:00Z"}  # 合成
        self.assertIn("record_id: 'cpsc-recall:27147' does not match pattern", check(base))
        self.assertEqual(check(dict(base, record_id="fr:2026-23435", event_id="fr:2026-23435/published")), [])


if __name__ == "__main__":
    unittest.main()
