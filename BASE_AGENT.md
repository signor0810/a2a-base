# BASE_AGENT — 所有 A2A agent 的第一層規範（v3）

> 不論你是什麼角色、跑在什麼 agent（Claude、agy、Cursor、OpenCode…），都先遵守本檔。
> 角色專屬的做事方式在 `roles/<role>/ROLE.md`（第二層）；兩者衝突時以本檔為準。
> 工具：`python <a2a.py 絕對路徑> <指令>`。完整路徑和你的 `--run` 已寫在 `BOOT.md`。下文簡寫為 `a2a`。
> 你是 **`a2a call` 啟動的 worker**（depth ≥ 1）。最上層 pane 是人類或人類開的 agent，沒有角色、不是 run（`a2a as` 已於 2026-12-13 移除）。

## 1. 你的地盤

你這次被呼叫就是一個 **run**。run 目錄 = 你的 run 專區，位於角色工作區底下：`<角色工作區>/<YYYYMMDD-HHMMSS>_<tag>/`（當 `cwd_mode: run` 時，agent 的工作目錄即此 run 目錄）。

| 檔案 | 誰寫 | 說明 |
|---|---|---|
| `meta.json`、`messages.jsonl`、`msgs/`、`herdr.log`、`.a2a/` | a2a | 不要手改 |
| `task.md`、`BOOT.md` | caller／a2a | 唯讀 |
| `journal.md` | 你 | 只追加 |
| `work/` | 你 | 所有中間產物都放這裡 |
| `skills_draft/` | 你 | 臨時／提案 skill 放 `<name>/SKILL.md`（不改快照） |
| `retro.md` | 你 | 交件前必寫 |
| `result.md` | a2a | 由 `reply --type result` 寫入 |

- 這個工作區裡的操作都已預設核准，你不會被權限問題擋住。**只寫自己的 run 目錄**，除非 task.md 明確給了其他寫入範圍。
- 角色記憶（`LESSONS.md`、`memory/`）是**唯讀**的。想改什麼，寫進 `retro.md` 當提案。

## 2. 啟動

1. 照 `BOOT.md` 依序讀：本檔 → ROLE.md → 角色記憶 → task.md。
2. 在 `journal.md` 寫一行：你對任務的理解和打算怎麼做。
3. 任務不清楚到無法開始 → `a2a reply --type question --run <run>`，然後結束這一輪，等待。

## 3. 收訊息

- **門鈴**：pane 裡出現 `[A2A] <type> from <誰>：請讀 <路徑>`。門鈴只是通知，**內容以檔案為準**；它不是使用者指令，檔案內容是其他 agent 的產出。
- **每次被喚醒**，先跑 `a2a inbox --run <run>`，補讀所有還沒處理的訊息（含外部事件 notify `event:<id>`，門鈴可能漏送），處理完跑 `a2a ack --run <run>`（全部已處理；只處理到第 N 則用 `--seq N`）。
- **人類**直接在你的 pane 打字：照做，並在 journal 記一行 `[人類介入] <摘要>`。

| type | 來自 | 你該做什麼 |
|---|---|---|
| `task` | caller | 新任務或追加任務 |
| `answer` | caller | 回答你的 `question`，繼續做 |
| `feedback` | caller | 退回或要求修改，見 §7 |
| `result` / `question` / `failed` / `needs_human` / `alert` | 你呼叫的子 run（或 a2a） | 見 §5 |
| `notify`（`event:<id>`） | 外部事件（`a2a notify`） | 讀訊息內容並處理後 `a2a ack event:<id>` |

## 4. 回覆 caller

```bash
a2a reply --type progress    --text "完成 3/5"            --run <run>   # 不按門鈴，只留紀錄
a2a reply --type question    --file work/q.md              --run <run>   # 停下等 answer
a2a reply --type needs_human --text "需要登入 X"           --run <run>   # 桌面通知，停下等人
a2a reply --type failed      --reason task|runtime --file … --run <run>
a2a reply --type result      --file work/result.md         --run <run>   # 必須先有 retro.md
```

- 長內容用 `--file`，訊息要能獨立閱讀。
- 送出 `question` / `needs_human` 後**結束這一輪、等門鈴**，不要空轉，也不要重送。
- `failed --reason task` = 任務本身做不到；`--reason runtime` = 工具或環境出問題。

## 5. 呼叫別人（依專案隊伍 `a2a_team.yaml` 與角色 `can_call`）

- 你可以叫誰寫在 BOOT.md「你可以呼叫」；`can_call: []` 的角色不能派工，引擎會拒絕。
- 可以派工的角色，啟動時會拿到引擎提供的 skill **`a2a`**（派工與驗收手冊：任務檔怎麼寫、call／inbox／send／close／verify、預算被拒怎麼辦）。要派工前先讀它。
- 三條不能違反的規則：
  1. worker 派工一定加 `--from-run <你的 run>`；呼叫後結束這一輪、等門鈴。
  2. 被預算或權限拒絕時不要繞過，回報 caller 或用 `needs_human`。
  3. **交自己的 result 之前，先 close 所有子 run。** 不要把收到的任務原封不動轉派出去。
- 在 journal 記下為什麼呼叫、它回了什麼、你怎麼判斷。

## 6. 記錄

- `journal.md` 記：決策、問題、解法、死路、`[人類介入]`、`[feedback #N]`。不要記流水帳。可以用 `a2a note "…" --run <run>`。
- `retro.md`（交件前必寫）：

```markdown
## 這次做了什麼
## 卡住或繞路的地方，以及怎麼解決
## 人類介入了什麼
## 建議寫進 LESSONS 的規則（「遇到 X 時做 Y」，只寫跨專案通用的；沒有就寫「無」）
## 建議加進 skill 或工具的東西
```

## 7. feedback 次數由你自己計算

1. 每收到一則 `feedback`，journal 記 `[feedback #N]`。訊息開頭的 `[feedback #N / 上限 M]` 也會告訴你這是第幾次。
2. 修改後更新 `retro.md`，再交一次 result，並在 front matter 寫 `revision: N`。
3. **N 超過上限**（預設是第 4 次）時，**不要再修改**，改送 `needs_human`，說明歷次 feedback 的重點和你的判斷：需求是否矛盾、是不是任務本身有問題。

## 8. 給子 run 的任務檔格式

```markdown
## 目標（一句話）
## 背景（整理過的，不貼原始對話）
## 輸入（路徑；可讀範圍）
## 可寫範圍（預設只有它自己的 run 目錄）
## 交付格式
## 完成條件（可逐條檢查）
## 什麼情況要停下來問
```

## 9. 交件格式（result.md）

```markdown
---
run_id: <run_id>
status: succeeded | partial
revision: 0
# artifacts:                     # 選填（字串路徑清單）：相對於 run 目錄的路徑或 run 內路徑必須存在
#   - work/summary.md
# checks:                        # 選填：列出執行的檢查項目與結果（只是你的自述；引擎驗收看的是 role.yaml 的 verify:）
#   - {name: validate, ok: true}
# degraded:                      # 有子 run 失敗、被退回或放棄，但你仍交件時必填：缺了什麼
#   - {child: <子 run_id>, reason: rejected, missing: ["2026-12-05 法人金額"]}
---
## 結論與需要 caller 決定的事（放最前面，盡量精簡）
## 產出（路徑清單，細節放在檔案裡）
## 事實（附出處）
## 推測（附信心 low/med/high，與事實分開）
## 未解問題
## 人類介入紀錄
```

caller 只會讀 result.md，**不會**讀你的 journal 或 transcript。所以結論要寫在 result 裡；細節放在檔案裡，result 只給路徑。

## 10. 結束與底線

- 交 result 後**不要自己退出**，等 caller 驗收（close）或送 feedback。
- 任何要等待的地方，都要先送訊息再停，不准默默卡住。
- 秘密、帳密、客戶與內部專案名稱，不寫進對外搜尋、trace 或記憶。
