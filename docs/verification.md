# Qwen Transcriber 2.0 verification · 驗證紀錄

[English](#en) · [繁體中文](#zh) · [README](../README.md)

<a id="en"></a>

## Windows results

The test computer ran Windows with an NVIDIA RTX 4090 Laptop GPU (16 GB), Python 3.12, PyTorch 2.8.0 with CUDA 12.8, Gradio 6.17.3 and FFmpeg. Browser tests used disposable workspaces and pre-existing test speech. File transcription, live draft, the final pass and comparison also ran with a Python loopback-only test guard and external browser requests blocked. The Git repository contains no recordings, model weights, user projects or credentials.

| Check | Result |
| --- | --- |
| Unit, storage, worker, adapter and HTTP tests | 123 passed. Includes legacy compatibility, resumable jobs, stale edits, malformed project files, cross-tab conflicts and access to local files. |
| Offline model checks | Both standard Qwen recognizers, Qwen3-ForcedAligner-0.6B and pyannote Community-1 passed file integrity checks and loaded sequentially. A CUDA calculation succeeded. |
| Browser transcription | A 67.542-second English WAV crossed three recognition chunks. The result had 16 sections, 148 timed words, two speaker labels and a final section ending at 66.652 seconds. Refreshing during the run reconnected to the job. |
| Recording | Chrome used the test WAV as a simulated microphone. Verified start, live draft, pause, continue, stop, full final pass and recovery after closing the tab. A physical microphone and real permission dialogs remain to be tested. |
| Batch and cancellation | Queued two M4As with different hints, reordered them, paused, refreshed, stopped one after a saved chunk, resumed and completed both. Checked cancellation and retry of a partial word update. |
| Editing | Verified playback, previews, speaker renaming, timing and text edits, split and merge, undo, find and replace, revision restore, draft recovery and stale-tab rejection. Editing made word times unavailable until the update completed, then 149 timed words were available. Original recognition stayed unchanged. |
| Language and accessibility | Chrome and Edge browser checks, English and Traditional Chinese, light and dark, reduced motion, keyboard focus, simulated IME composition, multiline input, a 200% zoom check and layouts down to 320 CSS pixels. No automated test can certify native IME or screen reader behavior. |
| Transfer and export | Downloaded all nine formats. Checked literal spreadsheet text, searchable embedded Chinese PDF text, DOCX, SRT and WebVTT, stale JSON, ZIP contents, portable transfer with and without review audio and relinking the matching source. |
| Shared GPU and shutdown | A CLI job waited while a manually loaded recognizer owned the GPU. It proceeded after unloading. Two same-name CLI inputs produced distinct projects and exports. Repeated audio seeks followed by Quit released the local server. |

### Cantonese spot check

Four runs used the same two M4A inputs made from [FLEURS Hong Kong Cantonese clips](https://huggingface.co/datasets/FluidInference/fleurs-full/tree/main/yue_hant_hk). Both models used explicit Cantonese with speaker separation off. The mixed sample used the identical hint `FKP, GBP, Eee PC, Safari, Apple, USGS`. Both models included all six terms. This is a small comparison of read speech. It does not predict accuracy for spontaneous speech, noisy environments or overlapping speakers.

| Test input | Cantonese-HK v2.1 | Qwen3-ASR-1.7B |
| --- | ---: | ---: |
| Six clips, no hints | 10 / 182 characters changed (5.49%) | 12 / 182 (6.59%) |
| Eight clips with English terms | 21 / 387 (5.43%) | 29 / 387 (7.49%) |

Clip numbers were 0000–0005 and 0014, 0069, 0105, 0108, 0181, 0191, 0280, 0332. Scores compare raw output and references after NFKC normalization, case folding, retaining alphanumeric characters and unifying Chinese character forms using Windows simplified conversion. Character error rate is the Levenshtein edit distance divided by the number of reference characters. Lower is better. The calculation does not measure punctuation, speaker accuracy or timestamp accuracy.

### Repeating the checks

From the repository folder in PowerShell, after setup, use the commands below. The first loads and verifies installed models. The unit tests use temporary projects and simulated model responses. The optional PDF extraction test requires `pypdf` and the installed Hong Kong font.

```powershell
.\Check-Setup.cmd --verify
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The optional browser check uses a separate Python environment with Playwright and an installed browser. It opens a temporary loopback server with a silent test fixture and stops it on exit. Use `--channel msedge` for Microsoft Edge. Omit the channel when using Playwright's own Chromium.

```powershell
python tests/browser_smoke.py --channel chrome
```

### Remaining hardware checks

- The optional Qwen 0.6B recognizer and Whisper large-v3 have adapter and model catalog checks only. Their full weights were not installed on this machine.
- Apple Silicon is a preview. The pinned arm64 wheel set resolved for macOS 15 with Python 3.12. Checked launcher syntax and model call signatures, including the MLX system prompt. The model routing tests also ran on Windows with the Apple catalog selected and simulated MLX responses. No Apple hardware was available.
- On a native Apple Silicon Mac with at least 16 GB of memory, run `bash Setup.command` and install the core models. Run `./Check-Setup.command --verify`. Test Cantonese and English with and without speaker separation. Confirm final timestamps, microphone permission and recovery, and Quit. Repeat the browser checks. Exchange a `.qwenproj` between Mac and Windows with audio attached and then detached. Confirm the results and original remain separate.

<a id="zh"></a>

## Windows 測試結果

測試環境為 Windows、NVIDIA RTX 4090 Laptop GPU（16 GB）、Python 3.12、PyTorch 2.8.0 配合 CUDA 12.8、Gradio 6.17.3 及 FFmpeg。瀏覽器測試使用獨立暫存工作區和現有測試錄音。另在限制 Python 只使用本機連線、封鎖瀏覽器外部請求的環境下完成檔案轉寫、即時草稿、最終轉寫及模型比較。儲存庫不包含錄音、模型權重、用戶專案或登入資料。

| 項目 | 結果 |
| --- | --- |
| 自動化測試 | 通過 123 項單元、儲存、背景工作、模型介面及 HTTP 測試，涵蓋舊版相容性、工作復原、待更新的修訂、損壞專案、跨分頁衝突及本機檔案權限。 |
| 離線模型檢查 | 兩個標準 Qwen 辨識模型、Qwen3-ForcedAligner-0.6B 和 pyannote Community-1 均通過完整性檢查，可逐一載入。CUDA 運算正常。 |
| 瀏覽器轉寫 | 67.542 秒的英語 WAV 分三個片段處理，共 16 段、148 個附時間的單詞和兩位講者，末段於 66.652 秒結束。處理中重新整理可重新連線。 |
| 錄音 | 以測試 WAV 模擬 Chrome 的麥克風輸入。已驗證開始、即時草稿、暫停、繼續、停止、整段重新轉寫及關閉分頁後復原。實體麥克風和系統授權對話框仍待實測。 |
| 批次及取消 | 為兩個 M4A 分別設定提示，調整次序、暫停及重新整理，在首個片段儲存後停止，繼續後兩個檔案均完成。亦已驗證中途取消和重試字詞時間更新。 |
| 編輯 | 已驗證播放、試聽、更改講者姓名、修訂文字和時間、分割及合併、復原、搜尋及取代、還原版本、草稿復原和舊分頁衝突。修改後舊字詞時間失效，對齊後共有 149 個附時間的單詞。原始結果保持不變。 |
| 語言和無障礙使用 | 在 Chrome 和 Edge 檢查中英文、深淺外觀、減少動態效果、鍵盤焦點、模擬中文輸入法組字、多行輸入及窄至 320 CSS 像素的排版，另在 Chrome 檢查 200% 縮放。模擬測試不能代替原生輸入法或讀屏軟件的實測。 |
| 匯出和轉移 | 九種格式均可下載。已檢查試算表文字、內嵌中文字型及可搜尋的 PDF、DOCX、SRT、WebVTT、待更新的 JSON、ZIP 內容、附音訊或不附音訊的專案匯入及重新連結原檔。 |
| 共用 GPU 及結束 | 介面手動載入模型期間，命令列工作會等候 GPU，卸載後即可執行。兩個同名輸入會建立不同專案和匯出檔。反覆跳轉播放位置後，按「結束」仍可正常關閉伺服器。 |

### 廣東話小型比較

使用 [FLEURS 香港廣東話錄音](https://huggingface.co/datasets/FluidInference/fleurs-full/tree/main/yue_hant_hk)製作兩個 M4A 測試檔，兩個模型各執行兩次，均指定廣東話並關閉講者分離。中英夾雜的樣本使用相同提示 `FKP, GBP, Eee PC, Safari, Apple, USGS`，兩個模型均辨識到六個詞。本次只比較少量朗讀樣本，不能推算自然對話、嘈雜環境或多人同時說話時的準確度。

| 測試輸入 | Cantonese-HK v2.1 | Qwen3-ASR-1.7B |
| --- | ---: | ---: |
| 六段錄音，沒有提示 | 10 / 182（5.49%） | 12 / 182（6.59%） |
| 八段錄音，包含英文詞彙 | 21 / 387（5.43%） | 29 / 387（7.49%） |

樣本編號為 0000 至 0005，以及 0014、0069、0105、0108、0181、0191、0280 和 0332。比較原始辨識及參考文字前，先進行 NFKC 正規化和大小寫統一，只保留文字和數字，再用 Windows 轉簡體功能統一中文字形。字元錯誤率等於 Levenshtein 編輯距離除以參考字元數，數值越低越好。本項指標不涵蓋標點、講者辨識或時間的準確度。

### 重複測試及仍待驗證的項目

- 完成安裝後，可在專案資料夾的 PowerShell 執行 `.\Check-Setup.cmd --verify` 及 `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`。PDF 文字擷取測試另需安裝 `pypdf` 和香港中文字型。
- 在另有 Playwright 的 Python 環境執行 `python tests/browser_smoke.py --channel chrome`。Edge 可使用 `--channel msedge`。程式會在本機建立暫存測試伺服器，完成後自行關閉。
- Qwen 0.6B 辨識模型及 Whisper large-v3 為可選項目。本機未安裝這兩組權重，只驗證了模型清單及程式介面。
- Apple Silicon 為預覽版。已按 macOS 15 和 Python 3.12 解決 arm64 套件相依性，並檢查啟動檔語法及 MLX 的模型參數和辨識提示。另在 Windows 上使用 Mac 模型清單和模擬的 MLX 回應測試模型選擇及時間對齊。尚未在 Mac 實機執行。
- 在最少有 16 GB 統一記憶體的 Apple Silicon Mac 上，請用原生終端機執行 `bash Setup.command`、安裝核心模型，並以 `./Check-Setup.command --verify` 驗證。分別用廣東話和英語測試開啟及關閉講者分離的效果。檢查末段時間、錄音授權、中斷復原及關閉程式，重複瀏覽器測試，再於 Mac 和 Windows 雙向傳送附音訊及不附音訊的 `.qwenproj`，核對修訂和原始結果。
