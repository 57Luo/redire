# Redire

> Green is not proof. Return to red.

你的測試全部通過，但它們真的守得住需求嗎？

redire 執行專案原有的測試指令，並留下三種證據：

1. 實作還沒寫時，測試會失敗（`red`）。
2. 實作完成後，測試會通過，而且測試沒被改過（`green`）。
3. 把實作改壞，測試會轉紅（`mutate`）。

它不綁語言，也不綁開發流程。

它只用在開發中：從寫測試開始，到整份工作提交之前。開發新功能、修 bug、替既有程式補測試都適用。合併之後有沒有弄壞東西，由一般的完整測試檢查。

## 有測試失敗，不代表這條需求有人守

```python
def test_rejects_when_stock_is_short():      # 需求：庫存不足時拒絕，剛好足夠時接受
    with pytest.raises(ValueError):
        checkout(stock=1, quantity=5, price=10)

def test_amount():                           # 需求：金額是數量乘單價
    assert checkout(stock=2, quantity=2, price=10) == 20
```

把 `quantity > stock` 改成 `quantity >= stock`，庫存剛好足夠時就會被拒絕。這時有測試失敗，但失敗的是「金額」的測試，它只是碰巧用了 2 件庫存買 2 件。哪天有人把它改成買 1 件，這個錯誤就沒有測試會發現。

一般的 mutation testing 只看有沒有測試失敗，會算成抓到。redire 知道每個測試守哪條需求，回報 `wrong-test`，並要求補上這條需求自己的測試。

## 安裝

需要 Python 3.11 以上與 Git。沒有其他執行期依賴。

```
uv tool install git+https://github.com/57Luo/redire
```

更新：`uv tool upgrade redire`

## 使用

操作說明都在指令裡，不在這份文件。在專案的工作流程或 agent 的指示檔寫一句：

```text
測試用 redire 驗收。先執行 redire --help，照它的步驟做。
```

- `redire --help`：整個流程的順序。
- `redire red --help`、`redire run --help`：對照表與改壞計畫的格式。
- `redire view`：給選改壞處的人，說明怎麼選。
- 每個指令的輸出：`next` 寫下一步要做什麼。

在腳本或 hook 中，檢查 `redire status` 的結束碼：0 成立，1 不成立，2 用法或環境錯誤。用 `pwsh -Command` 執行時，PowerShell 會把 2 變成 1，要在指令後面加 `; exit $LASTEXITCODE`，或改讀 JSON 的 `exit_code`。紀錄存在本機的 `.git`，所以要在產生紀錄的同一個工作目錄檢查。

## 支援的測試框架

pytest、Vitest、node:test、Dart 與 Cargo，在 Windows 11 上有自動測試。其他能輸出 JUnit XML 的框架只要改設定，但沒有測試過。`redire init` 產生的 `redire.toml` 有每一種的寫法。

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

操作說明寫在 `src/redire/guide.py` 與 `src/redire/template.py`。不要在這份文件另寫一份。
