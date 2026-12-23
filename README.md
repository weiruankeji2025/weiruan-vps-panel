# 🖥️ weiruan-vps-panel · VPS 资产到期监控面板

威软科技出品。把手里一堆 VPS / 独立服务器 / 域名式资产管起来：**什么时候到期、还剩几天、月均花多少钱、续费链接在哪**，一屏看清，再也不怕机器悄悄过期被删。

零依赖（Python 3.10+ 标准库），单文件 `app.py`，数据存本地 JSON。

## 功能

- 资产 CRUD：名称、商家、IP、地区、套餐、价格/币种、计费周期（月/季/半年/年/两年/三年/一次性）、购买日、到期日、续费链接、备注、标签
- 到期分级：`expired` 已过期 / `critical` 7 天内 / `warning` 30 天内 / `ok` 正常，按剩余天数自动排序
- 统计卡：资产总数、30 天内到期数、已过期数、按币种月均成本
- 「已续费」一键顺延：按计费周期推到期日（已过期从今天起算）
- 搜索 + 状态筛选；JSON 导入（`assets.example.json` 格式）/ 导出
- 提醒清单接口 `/api/reminders?days=30`，可接 cron + 推送脚本（TG/ntfy/邮件自理）
- 可选 Token 鉴权（`PANEL_TOKEN`），深色面板，手机可看

## 快速开始

### Docker（推荐）

```bash
cp .env.example .env   # 改 PANEL_TOKEN
docker compose up -d
# 打开 http://你的IP:8080
```

### 直接运行

```bash
PANEL_TOKEN=change-me python3 app.py        # 默认 8080 端口
PORT=9000 DATA_FILE=data/assets.json python3 app.py
```

> ⚠️ 不设 `PANEL_TOKEN` 时无鉴权，只建议内网/本机使用；公网部署务必设 Token 并建议套 HTTPS 反代。

## API

除 `/` 与 `/healthz` 外，设了 Token 时需带请求头 `X-Panel-Token: <token>`（或 `?token=`）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/assets?q=&status=` | 资产列表（带 `days_left`/`status`/`monthly_cost`） |
| POST | `/api/assets` | 新增，字段见 `assets.example.json`，`name` 必填 |
| PUT | `/api/assets/<id>` | 修改（未传字段保留） |
| DELETE | `/api/assets/<id>` | 删除 |
| POST | `/api/assets/<id>/renew` | 已续费：按周期顺延到期日 |
| GET | `/api/stats` | 统计 |
| GET | `/api/reminders?days=30` | N 天内到期（含已过期）清单 |
| GET | `/api/export` / POST `/api/import` | 导出 / 批量导入（数组） |
| GET | `/healthz` | 健康检查 |

到期提醒 cron 示例（每天 9 点把 7 天内到期的推到 ntfy）：

```bash
0 9 * * * curl -s -H "X-Panel-Token: change-me" "http://127.0.0.1:8080/api/reminders?days=7" \
  | python3 -c "import sys,json;print('\n'.join(f\"{a['name']} 还剩 {a['days_left']} 天\" for a in json.load(sys.stdin)))" \
  | curl -s -d @- https://ntfy.sh/你的主题
```

## 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `PORT` | `8080` | 监听端口 |
| `DATA_FILE` | `data/assets.json` | 数据文件 |
| `PANEL_TOKEN` | 空 | 面板 Token，空=无鉴权 |

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖到期分级边界、月均成本、校验、CRUD/续费/统计/落盘、HTTP 鉴权与导入导出全流程。

## 许可

[GPL-3.0](LICENSE) · 威软科技 [weiruan.org](https://weiruan.org)
