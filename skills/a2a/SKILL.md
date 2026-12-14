---
name: a2a
description: "Use the a2a CLI as a caller: dispatch a task to another role (a2a call), read replies (a2a inbox), give feedback, accept or reject (a2a close), test a role's model (a2a doctor --role), and read token usage (a2a usage). Use whenever you need another role to do work or must handle a reply from one."
---

# a2a：當呼叫者時怎麼用

> 這份手冊由引擎提供（`base/skills/a2a/`），啟動時放進可以派工的角色（`can_call` 不是 `[]`）。角色包裡不要放自己的 `skills/a2a`：快照會略過它。

worker 端（收任務、reply、retro）的規範在 BASE_AGENT.md；這個 skill 是**派工與驗收**這一端。

## 指令在哪裡打
- **用你自己的 shell 工具執行**（Claude Code 的 Bash、agy 的 run_command、Cursor／OpenCode 的 shell）。a2a 靠環境變數 `HERDR_PANE_ID` 認出「你這個 pane」，你的 shell 工具繼承了它，所以門鈴會回到你這裡。
- 人類也可以在 Claude Code 對話框打 `! a2a ...`，效果相同。
- 不要在另一個普通終端機 pane 打：那個 pane 會變成 caller，回覆的門鈴會送到那裡，不是你。
- 指令名稱：BOOT.md 寫的完整路徑 `python <a2a.py>`；最上層若已把 a2a 放上 PATH，就是 `a2a`。

## 誰可以叫誰
- 只能叫專案 `a2a_team.yaml` 隊伍裡的角色。`can_call` 省略＝隊伍內都可叫；`[]`＝單向 worker（不能派工）；`[a, b]`＝只能叫列出的角色。對方若有非空的 `callable_by`，只有清單內的角色能叫它（無角色的最上層一律放行）。
- 可以叫和自己同名的角色（每次呼叫都是新的 instance），但整條呼叫鏈不能超過 `max_depth`。不要把收到的任務原封不動轉派出去。
- 整棵呼叫樹有預算：每個 run 能派的子 run 數、整棵樹的 run 總數有上限；查詢 `a2a budget <你的 run>`。

## 派工
1. 寫任務檔（用寫檔工具）：目標、背景、輸入（一律絕對路徑）、可寫範圍、交付格式、完成條件、什麼情況要停下來問。對方看不到你的對話。
2. 最上層：在專案資料夾執行 `a2a call <role> --file <任務檔>`。
   worker：`a2a call <role> --file <任務檔> --from-run <你的 run 資料夾>`。
3. 可選：`--agent agy --model "Gemini 4 Hydrogen (Medium)"` 換 agent／model；`--var NAME=VALUE` 覆寫對方的參數。
4. 派完就結束這一回合，等 `[A2A] ...` 門鈴，不要一直 poll。
5. 被拒（exit 2）時看訊息：`preflight:` 是 model 名稱或資產錯了（先 `a2a doctor --role`）；`budget:` 是整棵樹的派工上限到了，不要繞過，回報上層或請人 `a2a budget <run> --set ...` 放寬。

## 收件與驗收
- `a2a inbox`：列出還沒讀的回覆（門鈴漏了也看得到）。
- `a2a status <run_id>`：看狀態。
- 讀對方的 `result.md`。要改：`a2a send <run_id> --type feedback --file fb.md`；回答問題：`--type answer`。
- 結案：`a2a close <run_id> --verdict accepted|rejected`（關 pane、收 session、記 token 用量）。所有子 run 結案後才能交自己的件。
- 對方角色有 `verify:` 檢查時，`close --verdict accepted` 會先執行；沒過就不能 accepted（看 `<run>/verify.json`）。也可先自己跑 `a2a verify <run_id>`。
- 一整串都不要了：`a2a close <run_id> --verdict abandoned --recursive`（由下往上關掉所有子孫）。
- 有子 run 失敗或放棄但你仍交件：在 result.md front matter 寫 `degraded:` 說明缺了什麼。

## 檢查與量測
- `a2a team check`：隊伍裡有哪些角色、agent/model、參數。
- `a2a doctor --role <role>`：用角色設定的 agent/model 送一句話，幾秒內知道模型名稱對不對、登入是否有效（`--fallbacks` 連備援一起測）。
- `a2a usage <run_id>`、`a2a usage --role <role>`：token 用量；`a2a usage --file <transcript>` 量任何 session。「—」= 該 CLI 不回報這欄。
- `a2a budget <run_id>`：這棵呼叫樹的預算與目前 run 數。
