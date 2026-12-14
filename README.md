# a2a_base — Herdr 上的 Agent-to-Agent 基礎層

所有 agent 共用的第一層：派工與回覆、呼叫樹預算、外部通知（`a2a notify`）、角色包圍堵與 trace／session 回收。角色（intern、reporter、stock_data_collector、newscollecter…）是疊在上面的第二層，各自是獨立的 git repo。

**完整說明**：`docs_v3/claude/ARCHITECTURE_v3.html`（主頁，含角色、Linux 安裝、兩份 token 實測分頁）。原始內容在 `docs_v3/claude/_parts/`，改完執行 `python docs_v3/claude/_build.py` 重建。

| 檔案 | 用途 |
|---|---|
| `docs_v3/claude/` | 架構說明（多頁）與其原始檔 |
| `_old/` | 已退役文件（v2、v0.3 規格、2026-12-06 的單頁 v3、reporter 版文件、C／D 審查） |
| `BASE_AGENT.md` | 所有 worker 第一個讀的共同規範 |
| `ROLE_REVIEW.md` | 角色 review session 照著做的 prompt |
| `create_role_guide.md` | 從角色草稿建立第一版角色包時照著做的 prompt（只管 A2A 相容） |
| `skills/a2a/` | 引擎提供的派工手冊（只給 `can_call` 不是 `[]` 的角色） |
| `a2a.config.yaml` | 機器設定：`vars`、`role_vars`、預算、`guard_mode`、`agents.<key>.*` |
| `registry.yaml` | 角色登記表：角色名稱 → 角色包路徑 |
| `D:/Project/a2a/roles/<role>/`（`roles_root`） | 角色包：`role.yaml`、`ROLE.md`、`skills/`、`tools/`、`LESSONS.md`、`memory/`、`evals/`、`CHANGELOG.md`、`assets/`（gitignored） |
| `bin/a2a.py` ＋ `bin/a2a_lib/` | 引擎 CLI（`store`／`herdr`／`admin`／`protocol`／`budget`／`evolve` ＋ 4 家 adapters） |
| `tests/` | 離線單元、併發與 golden 測試（stdlib `unittest`，57 項） |
| `reviews/` | 外部與紅隊審查報告、案例紀錄 |
| `state/`、`logs/` | `runs.jsonl`、`active_runs.json`、`ring/` 與 `herdr-*.log`（皆 gitignored） |

## 快速開始

```bash
python bin/a2a.py doctor                                   # 驗證 Herdr、vars、繼承設定與環境
python bin/a2a.py doctor --role newscollecter              # 用角色的 agent/model 送一句話
python bin/a2a.py team init --roles newscollecter,intern --project myproj
python bin/a2a.py call NewsCollecter --text "幫我開啟新聞臺，給我連結"   # 最上層 pane 派工（名稱不分大小寫）
python bin/a2a.py list --active                            # 看呼叫樹
python bin/a2a.py inbox                                    # 子 run 回覆與 notify 事件
python bin/a2a.py close <run_id> --verdict accepted        # 先跑角色的 verify
python bin/a2a.py watch                                    # 建議在獨立 pane 常駐
```

需求：Python 3.8+、PyYAML、git、在 Herdr pane 裡執行（`HERDR_ENV=1`）。Windows 與 Linux（見安裝分頁）。

## 指令總覽

| 用途 | 指令 |
|---|---|
| 派工與控制 | `call`、`send`、`close [--recursive] [--save-eval]`、`retry [--fallback]`、`adopt`、`verify`、`save-eval`、`budget` |
| worker 回報 | `reply --type result\|question\|progress\|needs_human\|failed`、`note` |
| 收件與通知 | `inbox`、`ack`、`notify` |
| 查詢與巡檢 | `status`、`list [--active]`、`watch [--once]`、`history <role>`、`usage` |
| 角色與專案 | `new-role <name> [--from ROLE]`（預設從 intern 建空白骨架）、`install-role`、`roles`、`team init\|check [--write-guide]` |
| 診斷與維護 | `setup`、`doctor [--agent \| --role \| --clean-ws \| --reindex]`、`prune [--days N] [--yes]`（不加 `--yes` 只列出） |

2026-12-13 移除：`as`、`promote`、`review-pack`。詳細參數見主頁 §29。
