#!/usr/bin/env python3
"""威软科技 · VPS 资产到期监控面板 (weiruan-vps-panel)

零依赖（Python 标准库）：资产 CRUD、到期分级、统计、导入/导出、提醒清单。
数据存 JSON 文件（默认 data/assets.json），可选 PANEL_TOKEN 鉴权。
"""
import json, os, secrets, threading
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

VERSION = "1.0.0"
FIELDS = ("name", "provider", "ip", "region", "plan", "price", "currency",
          "billing_cycle", "purchase_date", "expiry_date", "renew_url", "note", "tags")
CYCLES = {"monthly": 30, "quarterly": 91, "semiannual": 182, "yearly": 365,
          "biennial": 730, "triennial": 1095, "once": 0}


def parse_date(s):
    if not s:
        return None
    return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()


def days_left(expiry, today=None):
    d = parse_date(expiry)
    if d is None:
        return None
    return (d - (today or date.today())).days


def status_of(days):
    """到期分级：expired / critical(<=7) / warning(<=30) / ok / unknown"""
    if days is None:
        return "unknown"
    if days < 0:
        return "expired"
    if days <= 7:
        return "critical"
    if days <= 30:
        return "warning"
    return "ok"


def enrich(asset, today=None):
    a = dict(asset)
    a["days_left"] = days_left(a.get("expiry_date"), today)
    a["status"] = status_of(a["days_left"])
    try:
        price = float(a.get("price") or 0)
    except (TypeError, ValueError):
        price = 0.0
    cycle_days = CYCLES.get(a.get("billing_cycle") or "yearly", 365)
    a["monthly_cost"] = round(price * 30.44 / cycle_days, 2) if cycle_days else 0.0
    return a


def validate(data):
    errors = []
    if not str(data.get("name") or "").strip():
        errors.append("name 必填")
    for f in ("purchase_date", "expiry_date"):
        if data.get(f):
            try:
                parse_date(data[f])
            except ValueError:
                errors.append(f"{f} 须为 YYYY-MM-DD")
    if data.get("billing_cycle") and data["billing_cycle"] not in CYCLES:
        errors.append(f"billing_cycle 须为 {sorted(CYCLES)} 之一")
    if data.get("price") not in (None, ""):
        try:
            if float(data["price"]) < 0:
                errors.append("price 不能为负")
        except (TypeError, ValueError):
            errors.append("price 须为数字")
    return errors


def clean(data):
    out = {f: data.get(f, "" if f != "tags" else []) for f in FIELDS}
    out["name"] = str(out["name"]).strip()
    if isinstance(out["tags"], str):
        out["tags"] = [t.strip() for t in out["tags"].split(",") if t.strip()]
    out["currency"] = out["currency"] or "CNY"
    out["billing_cycle"] = out["billing_cycle"] or "yearly"
    return out


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.items = []
        if self.path.exists():
            try:
                self.items = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(self.items, list):
                    self.items = []
            except (ValueError, OSError):
                self.items = []

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list(self, q="", status="", today=None):
        rows = [enrich(a, today) for a in self.items]
        if q:
            q = q.lower()
            rows = [r for r in rows if q in json.dumps(r, ensure_ascii=False).lower()]
        if status:
            rows = [r for r in rows if r["status"] == status]
        return sorted(rows, key=lambda r: (r["days_left"] is None, r["days_left"] or 0))

    def create(self, data):
        with self.lock:
            item = clean(data)
            item["id"] = secrets.token_hex(6)
            item["created_at"] = datetime.now().isoformat(timespec="seconds")
            self.items.append(item)
            self.save()
            return enrich(item)

    def update(self, item_id, data):
        with self.lock:
            for i, a in enumerate(self.items):
                if a.get("id") == item_id:
                    merged = {**a, **{k: v for k, v in data.items() if k in FIELDS}}
                    merged = {**clean(merged), "id": item_id,
                              "created_at": a.get("created_at", "")}
                    self.items[i] = merged
                    self.save()
                    return enrich(merged)
            return None

    def delete(self, item_id):
        with self.lock:
            before = len(self.items)
            self.items = [a for a in self.items if a.get("id") != item_id]
            if len(self.items) != before:
                self.save()
                return True
            return False

    def renew(self, item_id, today=None):
        """按计费周期顺延到期日（已过期则从今天起算）。"""
        with self.lock:
            for a in self.items:
                if a.get("id") == item_id:
                    from datetime import timedelta
                    days = CYCLES.get(a.get("billing_cycle") or "yearly", 365)
                    if not days:
                        return None
                    base = parse_date(a.get("expiry_date")) or (today or date.today())
                    if base < (today or date.today()):
                        base = today or date.today()
                    a["expiry_date"] = (base + timedelta(days=days)).isoformat()
                    self.save()
                    return enrich(a, today)
            return None

    def stats(self, today=None):
        rows = [enrich(a, today) for a in self.items]
        by = {}
        for r in rows:
            by[r["status"]] = by.get(r["status"], 0) + 1
        monthly = {}
        for r in rows:
            monthly[r["currency"]] = round(monthly.get(r["currency"], 0) + r["monthly_cost"], 2)
        return {"total": len(rows), "by_status": by, "monthly_cost_by_currency": monthly,
                "expiring_30d": sum(1 for r in rows if r["days_left"] is not None and 0 <= r["days_left"] <= 30)}

    def reminders(self, within_days=30, today=None):
        return [r for r in self.list(today=today)
                if r["days_left"] is not None and r["days_left"] <= within_days]


INDEX_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>威软 VPS 资产到期监控</title><style>
body{font-family:system-ui,sans-serif;background:#0b1020;color:#e6e9f2;margin:0;padding:20px}
h1{font-size:20px} .cards{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0}
.card{background:#151b33;border:1px solid #26305a;border-radius:10px;padding:12px 16px;min-width:110px}
.card b{font-size:22px;display:block} table{width:100%;border-collapse:collapse;background:#11172c}
th,td{padding:9px;border-bottom:1px solid #26305a;text-align:left;font-size:14px}
.badge{padding:2px 8px;border-radius:99px;font-size:12px}
.ok{background:#14532d}.warning{background:#713f12}.critical{background:#7f1d1d}
.expired{background:#450a0a;color:#fca5a5}.unknown{background:#334155}
input,select,button{background:#151b33;color:#e6e9f2;border:1px solid #26305a;border-radius:8px;padding:8px}
button{cursor:pointer} form{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0}
a{color:#7dd3fc} footer{color:#8b93b0;font-size:12px;margin-top:18px}
</style></head><body>
<h1>🖥️ 威软 VPS 资产到期监控面板</h1>
<div class="cards" id="cards"></div>
<input id="q" placeholder="搜索名称/商家/IP/地区…" oninput="load()">
<select id="st" onchange="load()"><option value="">全部状态</option>
<option value="expired">已过期</option><option value="critical">7天内</option>
<option value="warning">30天内</option><option value="ok">正常</option></select>
<form id="f">
<input name="name" placeholder="名称*" required><input name="provider" placeholder="商家">
<input name="ip" placeholder="IP"><input name="region" placeholder="地区">
<input name="plan" placeholder="套餐"><input name="price" placeholder="价格" type="number" step="0.01">
<input name="currency" placeholder="CNY" size="5">
<select name="billing_cycle"><option value="monthly">月付</option><option value="quarterly">季付</option>
<option value="semiannual">半年</option><option value="yearly" selected>年付</option>
<option value="biennial">两年</option><option value="triennial">三年</option><option value="once">一次性</option></select>
<label>到期 <input name="expiry_date" type="date"></label>
<input name="renew_url" placeholder="续费链接"><input name="note" placeholder="备注">
<button>＋ 添加资产</button></form>
<table><thead><tr><th>名称</th><th>商家/地区</th><th>IP</th><th>套餐</th><th>价格</th>
<th>到期日</th><th>剩余</th><th>状态</th><th>操作</th></tr></thead><tbody id="tb"></tbody></table>
<footer>威软科技 weiruan.org · weiruan-vps-panel v__VER__ · 数据存于服务器本地 JSON</footer>
<script>
const tok=localStorage.getItem('panel_token')||'';
const H=()=>tok?{'X-Panel-Token':tok,'Content-Type':'application/json'}:{'Content-Type':'application/json'};
async function api(p,m,b){let r=await fetch(p,{method:m||'GET',headers:H(),body:b?JSON.stringify(b):undefined});
 if(r.status===401){let t=prompt('请输入面板 Token');if(t){localStorage.setItem('panel_token',t);location.reload()}}
 return r.json()}
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function load(){
 let s=await api('/api/stats');
 cards.innerHTML=[['资产总数',s.total],['30天内到期',s.expiring_30d],
  ['已过期',(s.by_status||{}).expired||0],
  ['月均成本',Object.entries(s.monthly_cost_by_currency||{}).map(([k,v])=>k+' '+v).join(' / ')||'-']]
  .map(([k,v])=>`<div class="card"><b>${esc(v)}</b>${k}</div>`).join('');
 let rows=await api('/api/assets?q='+encodeURIComponent(q.value)+'&status='+st.value);
 tb.innerHTML=rows.map(r=>`<tr><td>${esc(r.name)}<br><small>${esc(r.note)}</small></td>
 <td>${esc(r.provider)}<br><small>${esc(r.region)}</small></td><td>${esc(r.ip)}</td><td>${esc(r.plan)}</td>
 <td>${esc(r.currency)} ${esc(r.price)}<br><small>≈${r.monthly_cost}/月</small></td>
 <td>${esc(r.expiry_date)}</td><td>${r.days_left===null?'-':r.days_left+' 天'}</td>
 <td><span class="badge ${r.status}">${r.status}</span></td>
 <td>${r.renew_url?`<a href="${esc(r.renew_url)}" target="_blank" rel="noopener">续费</a> `:''}
 <button onclick="renew('${r.id}')">已续费</button> <button onclick="del('${r.id}')">删除</button></td></tr>`).join('')
 ||'<tr><td colspan="9">暂无资产，先在上方添加。</td></tr>';}
async function del(id){if(confirm('删除该资产？')){await api('/api/assets/'+id,'DELETE');load()}}
async function renew(id){await api('/api/assets/'+id+'/renew','POST',{});load()}
f.onsubmit=async e=>{e.preventDefault();let d=Object.fromEntries(new FormData(f));
 let r=await api('/api/assets','POST',d);if(r.errors)alert(r.errors.join('\\n'));else{f.reset();load()}};
load();
</script></body></html>""".replace("__VER__", VERSION)


def make_handler(store, token=""):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            raw = body if isinstance(body, bytes) else (
                json.dumps(body, ensure_ascii=False).encode() if ctype.startswith("application/json")
                else str(body).encode())
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _auth_ok(self):
            if not token:
                return True
            given = self.headers.get("X-Panel-Token") or parse_qs(urlparse(self.path).query).get("token", [""])[0]
            return secrets.compare_digest(given, token)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 2_000_000:
                return None
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return None

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/":
                return self._send(200, INDEX_HTML, "text/html; charset=utf-8")
            if u.path == "/healthz":
                return self._send(200, {"ok": True, "version": VERSION})
            if not self._auth_ok():
                return self._send(401, {"error": "unauthorized"})
            qs = parse_qs(u.query)
            if u.path == "/api/assets":
                return self._send(200, store.list(qs.get("q", [""])[0], qs.get("status", [""])[0]))
            if u.path == "/api/stats":
                return self._send(200, store.stats())
            if u.path == "/api/reminders":
                try:
                    days = int(qs.get("days", ["30"])[0])
                except ValueError:
                    return self._send(400, {"error": "days 须为整数"})
                return self._send(200, store.reminders(days))
            if u.path == "/api/export":
                return self._send(200, store.items)
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._auth_ok():
                return self._send(401, {"error": "unauthorized"})
            u = urlparse(self.path)
            data = self._body()
            if data is None:
                return self._send(400, {"error": "invalid json / too large"})
            if u.path == "/api/assets":
                errors = validate(data)
                return self._send(400, {"errors": errors}) if errors else self._send(201, store.create(data))
            if u.path == "/api/import":
                rows = data if isinstance(data, list) else data.get("items", [])
                added, skipped = 0, 0
                for r in rows:
                    if isinstance(r, dict) and not validate(r):
                        store.create(r); added += 1
                    else:
                        skipped += 1
                return self._send(200, {"added": added, "skipped": skipped})
            parts = u.path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "assets"] and parts[3] == "renew":
                item = store.renew(parts[2])
                return self._send(200, item) if item else self._send(404, {"error": "not found / 一次性资产不可续费"})
            return self._send(404, {"error": "not found"})

        def do_PUT(self):
            if not self._auth_ok():
                return self._send(401, {"error": "unauthorized"})
            parts = urlparse(self.path).path.strip("/").split("/")
            data = self._body()
            if data is None or len(parts) != 3 or parts[:2] != ["api", "assets"]:
                return self._send(400, {"error": "bad request"})
            errors = validate({**data, "name": data.get("name", "x")})
            if errors:
                return self._send(400, {"errors": errors})
            item = store.update(parts[2], data)
            return self._send(200, item) if item else self._send(404, {"error": "not found"})

        def do_DELETE(self):
            if not self._auth_ok():
                return self._send(401, {"error": "unauthorized"})
            parts = urlparse(self.path).path.strip("/").split("/")
            if len(parts) == 3 and parts[:2] == ["api", "assets"] and store.delete(parts[2]):
                return self._send(200, {"deleted": True})
            return self._send(404, {"error": "not found"})

    return Handler


def main():
    port = int(os.environ.get("PORT", "8080"))
    data = os.environ.get("DATA_FILE", "data/assets.json")
    token = os.environ.get("PANEL_TOKEN", "")
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(Store(data), token))
    print(f"weiruan-vps-panel v{VERSION} http://0.0.0.0:{port} data={data} auth={'on' if token else 'off'}")
    server.serve_forever()


if __name__ == "__main__":
    main()
