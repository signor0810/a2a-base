# 角色 review：把 run 的經驗寫進角色包

你在一個**角色包**資料夾裡（有 `role.yaml`、`ROLE.md`）。這不是 A2A 的 worker run：你是使用者另外開的 review session，任務是根據這個角色（或它的前身 intern）最近的 run，把這個角色改好，然後 commit。使用者在旁邊，有不確定的地方就問。

## 0. 先讀
1. 材料：使用者會告訴你是**新角色**（剛用 `a2a new-role` 建立，第一次把做法寫進來）還是**改進**（既有角色定期改版），以及要看哪些 run。沒指定就跑 `python D:/Project/a2a/base/bin/a2a.py history <角色>`：它列出這個角色每個 run 的 verdict、verify、退件、人類介入、token 與 run 資料夾路徑；挑上次改版之後已結案的 run。
2. 本資料夾的 `role.yaml`、`ROLE.md`、`LESSONS.md`、`CHANGELOG.md`、`skills/`、`tools/`。
3. 引擎規範 `D:/Project/a2a/base/BASE_AGENT.md`：每個 worker 都會讀，角色包**不要重複**裡面的規則（交件格式、retro、訊息）。
4. 每個 run：`task.md` → `result.md` → `retro.md` → `journal.md`；有退件就讀 `msgs/*-feedback.md`；有 `skills_draft/` 就讀。

讀完先用 5 行以內向使用者報告：這些 run 在做什麼、哪些做法值得留下、你打算改哪些檔案。**等使用者同意再動手。**

## 1. 要決定的事（新角色一定要做，改進只改有證據的部分）
| 檔案 | 寫什麼 |
|---|---|
| `role.yaml` `purpose` | 一兩句：負責什麼、**不負責什麼** |
| `role.yaml` `can_call` | 會派工給誰；不派工就寫 `[]`（引擎就不會給它派工手冊） |
| `role.yaml` `runtime` | run 裡實際表現好的 agent／model |
| `role.yaml` `assets` | 大型或會被寫入的資料：寫絕對路徑，不要放進角色包（不進快照） |
| `role.yaml` `verify` | 至少一個能自動檢查產出的腳本（放 `tools/`，參數用 `{run}`、`{work}`） |
| `ROLE.md` | 專長、做事步驟、交付格式、什麼情況要停下來問。刪掉最上面的 TODO 段 |
| `skills/<名稱>/SKILL.md` | 從 `skills_draft/` 或重複出現的做法整理；一個 skill 一件事 |
| `tools/` | `work/` 裡可以重用的腳本；腳本內不要寫死某個 run 或專案的路徑 |
| `LESSONS.md` | 「遇到 X 時做 Y」，只寫跨任務通用的 |

## 2. 規則
1. **有證據才改**：每個改動都要能指出是哪個 run 的哪個檔案促成的。只在一個 run 出現的問題，先寫進 LESSONS；在 ≥2 個 run 出現，才改 ROLE.md 或 skill（新角色時只有一兩個 run，可以例外，但要在 CHANGELOG 寫明根據）。
2. **不要放 `skills/a2a`**：派工手冊由引擎提供。
3. **不要放秘密**（token、密碼、帶金鑰的 MCP 設定）；MCP 的路徑與金鑰用 `{變數}`，值放在 `a2a.config.yaml` 的 vars。
4. **不要放專案特有的內容**：客戶名稱、某個專案的路徑、某次任務的數字。這些屬於 task.md。
5. **不要改任何 run 資料夾**；它們是紀錄。
6. ROLE.md 要讓另一家 agent（Claude、agy、Cursor、OpenCode）也看得懂：不要依賴某家才有的功能，除非 `runtime.allowed_agents` 只有它。

## 3. 收尾
1. `role.yaml` 的 `version` +1（新角色維持 1）；`CHANGELOG.md` 加一段：改了什麼、根據哪些 run。
2. 在本資料夾執行 `git add -A`、`git commit`。
3. 跑 `python D:/Project/a2a/base/bin/a2a.py doctor --role <角色>` 確認模型可用。
4. 告訴使用者：改了哪些檔案、還沒處理的觀察、建議怎麼試（例如用 `evals/cases/<run>/task.md` 再派一次，和當時的 result 比較）。
