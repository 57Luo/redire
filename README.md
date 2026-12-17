# Redire

> Green is not proof. Return to red.

你的測試全部通過，但它們真的守得住需求嗎？

redire 執行專案原有的測試指令，並留下三種證據：

1. 實作還沒寫時，測試會失敗（`red`）。
2. 實作完成後，測試會通過，而且測試沒被改過（`green`）。
3. 把實作改壞，測試會轉紅（`mutate`）。

它不綁語言，也不綁開發流程。人、agent 和 CI 都用同一組指令。

## 安裝

需要 Python 3.11 以上與 Git。沒有其他執行期依賴。

```
uv tool install git+https://github.com/57Luo/redire
```

更新：`uv tool upgrade redire`

## 快速上手

以下用 Python 專案示範。

**1. 產生設定檔**

```
redire init
```

在專案根目錄產生 `redire.toml`。改成你的測試指令與路徑後提交：

```toml
[suite.main]
run = "python -m pytest {files} --junitxml={report}"
format = "junit"
code = ["src/**"]
tests = ["tests/**"]
```

執行測試時產生的檔案（例如 `__pycache__/`）必須列在 `.gitignore`，否則會被當成專案內容的變動。

**2. 先寫測試，再寫對照表 `map.json`**

```json
[{"requirement": "重試後目標端只有一份",
  "tests": [{"suite": "main", "file": "tests/test_sync.py", "name": "test_retry_keeps_one_copy"}]}]
```

```
redire red --group sync --map map.json
```

`group` 是一組一起驗收的需求，名稱自訂。
編譯式語言要先放好介面骨架，測試才編譯得過。編譯失敗不算紅燈。
實作已經存在時，`red` 把通過的測試記為 `already-green`，結束碼仍是 0。之後每個測試都必須被某一項改壞處弄紅。

**3. 寫實作，選改壞處，寫 `plan.json`**

```
redire view --group sync
```

```json
[{"id": "M1",
  "requirement": "重試後目標端只有一份",
  "file": "src/sync.py",
  "find": "if exists(target):\n        return",
  "replace": "pass",
  "intent": "忘記檢查目標端已存在"}]
```

`view` 顯示實作改了什麼，不顯示測試。寫測試的人或 agent 不得選改壞處：他會專挑測試一定抓得到的地方。另外找一個沒看過測試的人或 agent，只給他需求、`view` 的輸出與實作檔。找不到時照樣可以執行，但要在驗收紀錄註明改壞處不是獨立選出的。實作在 `red` 之前就存在時，`view` 沒有內容，改看需求與實作檔。

**4. 取得完整判定**

```
redire run --group sync --map map.json --plan plan.json
```

`run` 依序執行 `green`、`mutate`、`status`，判定與分開執行相同。對照表或計畫有錯時，它在執行測試前就停止。
有項目沒抓到時，補測試，執行 `redire red --group sync --map map.json --reason "補了什麼"`，再執行一次 `run`。`mutate` 會先跑上次沒抓到的項目，並在 stderr 逐項顯示結果。

下列情況使用個別指令：

- 還沒有 `plan.json`，只要確認測試通過：`green`。
- 選改壞處的人不能看到測試內容：`mutate --blind`。`run` 需要對照表，所以沒有這個選項。
- 只跑一部分改壞處：另存較短的計畫，交給 `mutate`。
- 在 CI 或 hook 檢查既有的證據，不執行測試：`status`。
- 還沒做改壞測試，只檢查測試紅過、現在是綠的：`status` 不給 `--plan`。此時 `notes` 會有 `mutations-not-checked`，結束碼 0 不代表測試守得住需求。從沒紅過的測試仍列為缺少證據，要用改壞處證明。

給了 `--plan` 時，`status` 只回答一件事：這份 `plan.json` 的每一項，是否都被這份 `map.json` 的測試抓到，而且是在目前的程式上。它不看先前計畫過什麼，所以兩份檔案要由驗收的一方保管。

## 怎麼選改壞處

- 從需求出發，問「最容易寫錯的方式是什麼」。
- 改判斷條件、順序、狀態清除或失敗處理。不要只改顯示文字。
- 一項只改一個判斷。`find` 在檔案中必須剛好出現一次。

## 結果

| 結果 | 意思 | 下一步 |
|---|---|---|
| `killed` | 該需求的測試轉紅 | 無 |
| `survived` | 沒有測試發現 | 補測試，或刪除無用的程式 |
| `wrong-test` | 只有其他需求的測試發現 | 補這個需求的測試，或改正計畫中的需求名稱 |
| `timeout` | 超過時限 | 重跑、延長 `timeout`，或換一種改法 |
| `not-run` | 改壞後無法編譯或載入，測試沒有執行 | 換一種改法 |

`killed` 的 `kind` 說明測試怎麼失敗：`assertion` 是斷言失敗，`error` 是程式拋出例外，`unknown` 是報告沒有足夠資訊。三者都算抓到。自己產生 JUnit 報告時，在斷言失敗的 `<failure>` 寫 `type="AssertionError"`，才會判為 `assertion`。

不是靠斷言抓到的項目，`status` 會列在 `notes`（`caught-without-assertion`），不影響結束碼。驗收時讀它的 `message`：

- 例外來自需求被破壞，例如忘記檢查空值：接受。
- 例外來自語法錯誤或載入失敗：換一種改法。測試在執行中才載入實作時，會出現這種情況。
- 測試沒有任何斷言：補上斷言。

計畫中只要有一項不是 `killed`，`status` 就不成立。改壞處若其實符合需求，由驗收的一方把它從 `plan.json` 移除，並在自己的審查紀錄說明理由。程式改寫後找不到 `find` 的原文時，更新 `plan.json` 再重跑。

`mutate` 最後會用還原後的原始碼再跑一次測試。沒有通過，或中途被中斷時，這一批結果全部作廢。清單很長時，分成多個檔案分次執行 `mutate`，最後用完整的 `plan.json` 檢查 `status`。

`mutate` 與 `run` 在改壞第一處之前，先用 `green` 的執行時間估算總時間。超過 15 分鐘時不執行，結束碼為 1，並列出估計時間（`estimated_minutes`）、要跑的處數（`mutations`）與每個套件跑一次的秒數（`seconds_per_run`）。減少改壞處，或用 `--max-minutes N` 接受較長的時間。

測試轉綠後才補的測試，或 `red` 之後改過的測試，沒有紅燈紀錄。它們必須被計畫中的某一項弄紅，`status` 才成立。

## 指令

| 指令 | 用途 |
|---|---|
| `init` | 產生設定檔 |
| `red --map FILE [--reason TEXT]` | 記錄實作前的失敗。測試在上次 `red` 後有改動時，必須給 `--reason`，而且先前的紅燈全部失效 |
| `green` | 確認測試通過，且未被修改 |
| `view [--context N]` | 顯示實作的變動，不含測試 |
| `mutate --plan FILE [--blind] [--max-minutes N]` | 逐項改壞、測試、還原。已抓到的項目不重跑。`--blind` 不輸出測試名稱與斷言訊息，給選改壞處、不該知道測試內容的人或 agent 用 |
| `status --map FILE [--plan FILE]` | 計畫的每一項是否都被抓到。不給 `--plan` 時只檢查紅燈與綠燈 |
| `run --map FILE --plan FILE [--max-minutes N]` | 依序執行 `green`、`mutate`、`status`，結束碼取自 `status`。`green` 不成立時停止。目前內容已有有效的 `green` 時直接沿用 |
| `recover` | `mutate` 或 `run` 被強制終止後，還原原始碼 |

除了 `init` 與 `recover`，每個指令都要 `--group`。

每個指令輸出一個 JSON 物件。結束碼：0 成立，1 不成立，2 用法或環境錯誤。
在 CI 或 hook 中，檢查 `redire status` 的結束碼。`notes` 不影響結束碼，驗收的人要另外讀。紀錄存在本機的 `.git` 內，所以要在產生紀錄的同一個工作目錄檢查。agent 的沙箱若禁止寫入 `.git`，要讓 redire 在沙箱外執行，否則結束碼為 2。

## 各測試框架的設定

| 框架 | `run` | `format` |
|---|---|---|
| pytest | `python -m pytest {files} --junitxml={report}` | `junit` |
| Vitest | `npx vitest run {files} --reporter=junit --outputFile={report}` | `junit` |
| node:test | `node --test --test-reporter=junit {files}` | `junit` |
| Dart | `dart test {files} --reporter json` | `dart-json` |
| Cargo | `cargo test --no-fail-fast -- --exact {names}` | `cargo` |

- 以上五種在 Windows 11 上有自動測試。其他能輸出 JUnit XML 的框架只要改設定，但沒有測試過。
- `flutter test --reporter json` 的格式與 Dart 相同，沒有測試過。
- `run` 不經過 shell，所以不能用 `&&` 或管線。路徑用正斜線。
- 一個 repo 可以有多個 `[suite.<name>]`，例如後端與前端各一個。用 `cwd` 指定執行目錄；設定檔與 JSON 內的路徑一律從專案根目錄算起。指令列的 `--map` 與 `--plan` 從目前目錄算起，有 `-C DIR` 時從 `DIR` 算起。
- 測試名稱要和報告一致。Vitest 與 Dart 的群組測試，名稱含群組名稱。
- 跨套件的測試，把它會用到的共用實作也列入該套件的 `code`。改壞處只能選在對照表用到的套件範圍內。
- 一個 crate 同時有 `lib.rs` 與 `main.rs` 時，各設一個套件，用 `--lib` 與 `--bin` 分開。同名測試出現在兩個執行檔時，工具不採用。
- Rust 測試寫在實作檔內時，加上 `inline_tests = "rust"`。
- 只有 `code` 與 `tests` 範圍內的檔案改變時，證據才會失效。自己寫的測試啟動腳本、lock 檔與測試框架的設定檔，都要列入 `code`，否則改了之後仍會沿用舊結果；它也會出現在 `view`，並且可以被選為改壞處。
- 其他選項：`env = { NAME = "value" }`、`timeout = 秒數`。
- `mutate` 的單項時限預設為 `green` 執行時間的 10 倍，最少 60 秒。

## 為什麼不要手動改壞再還原

- **Cargo**：還原時若保留舊的修改時間，Cargo 不會重新編譯，執行的仍是改壞的版本。
- **Python**：改動前後的檔案大小與修改時間（秒）相同時，Python 執行的仍是舊版，看起來像測試沒抓到。
- **編譯失敗看起來像測試失敗**：多數框架對兩者回報相同的結束碼。
- **沒跑到測試看起來像通過**：node:test 與 Cargo 在沒有符合的測試時，結束碼是 0。

redire 每次寫檔都把修改時間往後移，只認報告中實際出現的測試，並在最後用還原後的原始碼再跑一次。

## 它不保證什麼

- 改壞處選得好不好。紀錄會保留每一項改動，請抽查。
- 沒有列在對照表的需求。
- `map.json` 與 `plan.json` 是否完整。刪掉一條需求或一項改壞處，工具不會知道。
- 整個專案沒有退化。它只看對照表列出的測試，完整的回歸測試要另外跑。
- 紀錄沒有被竄改。紀錄存在本機，能執行 redire 的人也能改寫它。需要防範時，由驗收的一方在自己的環境重跑。
- 測試指令在 `red` 與 `green` 之間沒有改變。`redire.toml` 的變動要由驗收的一方審查。

`mutate` 與 `run` 會暫時修改工作目錄的原始碼。執行期間不要編輯同一個專案。

## 名稱由來

拉丁文 `redīre` 的意思是「返回」。測試從紅燈開始，實作讓它轉綠，Redire 再故意改壞實作，讓它回到紅燈。

把 `REDIRE` 的字母重新排列，就是 `I ERRED`（我犯了錯）。

## 開發

設計理由與判定規則見 [docs/design.md](docs/design.md)。

```
uv run pytest
```

缺少 Dart、Cargo 或 Node 時，對應的測試會略過。Vitest 測試會從 npm 下載套件。

新增報告格式：在 `src/redire/readers.py` 加一個讀取器，並在 `tests/test_runners.py` 加一個範例專案。其他檔案不得出現語言或框架名稱，有測試檢查。
