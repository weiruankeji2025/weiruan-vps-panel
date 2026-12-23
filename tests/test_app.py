import json, sys, tempfile, threading, unittest, urllib.request, urllib.error
from datetime import date
from http.server import ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app

TODAY = date(2026, 12, 23)


class LogicTest(unittest.TestCase):
    def test_status_boundaries(self):
        self.assertEqual(app.status_of(-1), "expired")
        self.assertEqual(app.status_of(0), "critical")
        self.assertEqual(app.status_of(7), "critical")
        self.assertEqual(app.status_of(8), "warning")
        self.assertEqual(app.status_of(30), "warning")
        self.assertEqual(app.status_of(31), "ok")
        self.assertEqual(app.status_of(None), "unknown")

    def test_enrich_monthly_cost(self):
        a = app.enrich({"name": "x", "price": 365, "billing_cycle": "yearly",
                        "expiry_date": "2026-12-30", "currency": "CNY"}, TODAY)
        self.assertEqual(a["days_left"], 7)
        self.assertEqual(a["status"], "critical")
        self.assertAlmostEqual(a["monthly_cost"], 30.44, places=2)

    def test_validate(self):
        self.assertTrue(app.validate({}))
        self.assertTrue(app.validate({"name": "a", "expiry_date": "2026/01/01"}))
        self.assertTrue(app.validate({"name": "a", "price": -1}))
        self.assertTrue(app.validate({"name": "a", "billing_cycle": "weekly"}))
        self.assertEqual(app.validate({"name": "a", "expiry_date": "2027-01-01", "price": "10"}), [])

    def test_store_crud_renew_stats(self):
        with tempfile.TemporaryDirectory() as d:
            s = app.Store(Path(d) / "a.json")
            a = s.create({"name": "DMIT", "provider": "DMIT", "price": 11.9, "currency": "USD",
                          "billing_cycle": "monthly", "expiry_date": "2026-12-20"})
            b = s.create({"name": "搬瓦工", "price": 500, "billing_cycle": "yearly",
                          "expiry_date": "2027-12-23"})
            self.assertEqual(len(s.list(today=TODAY)), 2)
            self.assertEqual(s.list(q="dmit", today=TODAY)[0]["name"], "DMIT")
            self.assertEqual(s.list(status="expired", today=TODAY)[0]["id"], a["id"])
            renewed = s.renew(a["id"], today=TODAY)  # 已过期 -> 从今天 +30 天
            self.assertEqual(renewed["expiry_date"], "2027-01-22")
            upd = s.update(b["id"], {"region": "洛杉矶"})
            self.assertEqual(upd["region"], "洛杉矶")
            self.assertEqual(upd["name"], "搬瓦工")  # 未传字段不被清掉
            st = s.stats(today=TODAY)
            self.assertEqual(st["total"], 2)
            self.assertIn("USD", st["monthly_cost_by_currency"])
            self.assertEqual(len(s.reminders(30, today=TODAY)), 1)
            self.assertTrue(s.delete(b["id"]))
            self.assertFalse(s.delete(b["id"]))
            # 落盘可重读
            self.assertEqual(len(app.Store(Path(d) / "a.json").items), 1)


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store = app.Store(Path(self.tmp.name) / "a.json")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(store, token="secret"))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.tmp.cleanup()

    def req(self, path, method="GET", body=None, token="secret"):
        r = urllib.request.Request(self.base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", "X-Panel-Token": token})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_auth_and_crud_flow(self):
        self.assertEqual(self.req("/api/assets", token="wrong")[0], 401)
        code, item = self.req("/api/assets", "POST",
                              {"name": "测试机", "expiry_date": "2027-01-01", "price": 100})
        self.assertEqual(code, 201)
        self.assertEqual(self.req("/api/assets", "POST", {"expiry_date": "x"})[0], 400)
        code, rows = self.req("/api/assets")
        self.assertEqual((code, len(rows)), (200, 1))
        code, imp = self.req("/api/import", "POST",
                             [{"name": "导入机", "expiry_date": "2027-06-01"}, {"bad": 1}])
        self.assertEqual(imp, {"added": 1, "skipped": 1})
        self.assertEqual(self.req("/api/stats")[1]["total"], 2)
        self.assertEqual(len(self.req("/api/export")[1]), 2)
        self.assertEqual(self.req(f"/api/assets/{item['id']}", "DELETE")[0], 200)
        self.assertEqual(self.req("/api/nope")[0], 404)

    def test_index_and_health_public(self):
        with urllib.request.urlopen(self.base + "/healthz", timeout=5) as r:
            self.assertTrue(json.loads(r.read())["ok"])
        with urllib.request.urlopen(self.base + "/", timeout=5) as r:
            self.assertIn("威软 VPS", r.read().decode())


if __name__ == "__main__":
    unittest.main()
