<a id="top"></a>

# Local Transcriber · 本機語音轉寫

[English](#english) | [繁體中文](#traditional-chinese)

<a id="english"></a>

## English

Transcribe audio and video on a Windows PC. The default **Cantonese-HK v2.1** model is tuned for Hong Kong Cantonese mixed with English. The original **Qwen3-ASR-1.7B** is available for multilingual recordings and comparison.

![Local Transcriber with Cantonese and automatic model selection](docs/images/preview-en.png)

### Features

- English and Traditional Chinese controls with Windows, light and dark themes.
- One local audio/video file at a time, with playback, language selection, speaker separation, and optional known speaker count.
- Optional hints for names, acronyms, vocabulary and background. Each audio chunk receives your exact text. Hints guide recognition and cannot request summaries, translation or rewriting.
- Paginated timestamped sections, text/time/speaker editing, bounded audio previews, and speaker display names.
- Explicitly saved presets and reopenable projects, with owned recording copies and immutable original results.
- TXT, speaker TXT, SRT and JSON exports. Editing text or timing marks word timestamps for realignment.
- Separate inference workers, structured progress, cancellation, revision-conflict protection, and a GPU lock shared with the CLI.
- Memory-aware GPU/CPU offload and CPU fallback. Only one transcription model loads per recording. **Qwen3-ForcedAligner-0.6B** handles timestamps and **pyannote Community-1** provides optional speaker labels.

### Choose a transcription model

**Spoken language** defaults to **Cantonese**. **Transcription model** defaults to **Automatic** and displays the model it will use.

| Spoken language | Automatic selection |
| --- | --- |
| Cantonese, including speech mixed with English | Cantonese-HK v2.1 |
| English, Mandarin Chinese or any other listed language | Qwen3-ASR-1.7B |
| Auto-detect | Qwen3-ASR-1.7B detects the language and transcribes the file |

Choose **Qwen3-ASR-1.7B** manually to compare the original model on the same Cantonese audio. Each run creates a separate project. When projects share a name, the picker shows the model beside each name. The exported JSON also identifies the model used.

Presets remember the language and model setting. A manual selection of **Cantonese-HK v2.1** returns to **Automatic** if you switch away from Cantonese.

If the language is unknown, choose **Auto-detect**. For a known Cantonese recording, select **Cantonese** directly. Long pauses and room noise can produce spurious text. The app skips silence and screens out quiet, steady noise for Cantonese-HK. Review important names, numbers and passages against the audio.

### Requirements

The tested environment is **Windows, Python 3.12 and an NVIDIA CUDA-capable GPU**, with PyTorch 2.8.0 + CUDA 12.8. The runner requires CUDA even when a model falls back to CPU.

Allow disk space for the Python environment, four separately downloaded models, source files and review audio. The Cantonese-HK download adds about 4.1 GB. Available GPU memory and RAM determine performance.

Install FFmpeg and FFprobe on `PATH`. You can also place the tested Windows FFmpeg 7.1.1 shared build in the following folder.

```text
runtime/ffmpeg/ffmpeg-7.1.1-full_build-shared/bin/
```

The optional TorchCodec file reader can have Windows DLL compatibility issues. Application inference uses FFmpeg-decoded waveforms instead.

### Installation

Clone this repository and run the following commands in PowerShell from its directory.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install torch==2.8.0+cu128 torchaudio==2.8.0+cu128 --index-url https://download.pytorch.org/whl/cu128
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`requirements.txt` pins direct dependencies. `requirements-lock.txt` records the full tested environment.

Complete these steps to install the models.

1. Accept the access conditions for [pyannote Community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) with your own Hugging Face account.
2. Create a read token with access to that model.
3. Run `HuggingFace-Login.cmd` and enter the token in its local console. It is stored under ignored `runtime/huggingface/`, never in application source.
4. Run `Download-Models.cmd` to download both recognizers, the forced aligner and the speaker model. This step needs internet access.
5. Run `Check-Setup.cmd` to test GPU computation and load both recognizers in turn offline.

**Upgrading an existing installation** with the original models already present? After updating the source, download just the new model once. No additional Hugging Face login is required for this public model.

```powershell
.\.venv\Scripts\python.exe download_models.py --only cantonese-hk
```

This downloads the pinned [Koelony v2.1 Transformers weights](https://huggingface.co/koelony/Qwen3-ASR-1.7B-Cantonese-HK/tree/0b047e88d6f3b3521874a5ba7b76b963731d1516) and their supporting files, skipping the duplicate ComfyUI weights. The original model stays in its own folder.

Model weights, FFmpeg binaries, credentials, recordings, and transcripts are **not included** in this repository. Model availability and gated access remain subject to upstream requirements.

### Run and stop

Double-click **Open-Transcriber.cmd** to open `http://127.0.0.1:7860`. Reopening the launcher reconnects to an existing instance.

Choose an audio or video file, check **Spoken language**, adjust speaker settings and add optional hints. Select **Start transcription**. The interface language changes the controls without translating your audio.

**Stop processing** cancels the owned inference worker. To exit the application, press **Ctrl+C** in the launcher console, then close it. Closing a browser tab does not stop the server. The app does not install a Windows startup task.

See [UI-GUIDE.txt](UI-GUIDE.txt) for editing, presets, saved projects, and realignment.

#### CLI

```powershell
.\.venv\Scripts\python.exe transcribe.py "C:\path\voice-memo.m4a"
.\.venv\Scripts\python.exe transcribe.py "C:\path\voice-memo.m4a" --language Cantonese --model qwen
.\.venv\Scripts\python.exe transcribe.py "C:\path\interview.wav" --language English --speakers 2 --context "MTR, Admiralty"
.\.venv\Scripts\python.exe transcribe.py "C:\path\lecture.mp4" --language auto --skip-diarization
```

The CLI uses the same Cantonese default. `--model` accepts `auto`, `qwen` or `cantonese-hk` (Cantonese only). `Transcribe.cmd` also provides a file picker. Results live in unique project directories under `Transcripts/`.

### Editing and privacy

Editing preserves original machine results under each project's `original/` directory. Saved corrections drive current exports. If text or timing changes, JSON exposes `words: null` and `needs_realign` until **Update word timestamps** succeeds. Saved corrections survive a failure or cancellation. Revision checks prevent an older browser tab from overwriting newer edits.

Runtime inference is configured offline after setup. The UI binds to `127.0.0.1`, with public sharing and analytics disabled. File serving permits project/cache files and blocks model, credential, and environment directories. Projects and explicitly saved presets can contain sensitive text. They remain local and Git ignores them.

### Tests and validation

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The automated tests use mocks and isolated subprocesses without downloading models or running GPU inference. They cover model selection, language and hint forwarding, presets, exports, editing, worker recovery, cancellation and GPU locking.

A separate browser integration run used a 67.542-second synthetic English recording with two voices to check speaker labels, timestamps across chunks, editing, exports and realignment. Test recordings and local verification records are excluded from the repository.

Both recognizers were also tested on the same Cantonese M4A files, assembled from [FLEURS Hong Kong Cantonese samples](https://huggingface.co/datasets/FluidInference/fleurs-full/tree/main/yue_hant_hk). The checks covered automatic routing, a manual override, English vocabulary hints, reopening projects, edits and realignment.

The UI was checked in both languages/themes, at narrow widths and 200% layout scaling, with keyboard focus, composition-key events, reduced motion, contrast checks, and conflicting edits from two tabs.

### Scope and upstream projects

V1 edits existing sections only. Section split/merge, waveform editing, batch processing, summaries, and translation are not included. Automatic speaker IDs do not identify real people.

- [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR)
- [Koelony Cantonese-HK v2.1](https://huggingface.co/koelony/Qwen3-ASR-1.7B-Cantonese-HK)
- [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B)
- [pyannote.audio](https://github.com/pyannote/pyannote-audio)
- [Gradio](https://github.com/gradio-app/gradio)

This is an independent application integrating those projects. Upstream packages and model weights retain their respective licenses and access terms. This repository does not redistribute them. No application source-code license has been selected yet.

---

<a id="traditional-chinese"></a>

## 繁體中文

在 Windows 電腦上將音訊或影片轉成逐字稿。預設的 **Cantonese-HK v2.1** 專為香港廣東話及夾雜英語的語音而設。你也可使用原版 **Qwen3-ASR-1.7B** 處理其他語言，或比較兩個模型的轉寫結果。

![本機語音轉寫的繁體中文介面，預設廣東話及自動選擇模型](docs/images/preview-zh.png)

### 功能

- 英文及繁體中文介面；外觀可跟隨 Windows，或手動選擇淺色／深色。
- 每次處理一個本機音訊或影片檔，支援播放、指定錄音語言、區分講者及設定講者人數。
- 可填寫人名、縮寫、專用詞彙及背景資料作為辨識提示。每段錄音均會收到完全相同的提示。提示不能用來要求摘要、翻譯或改寫。
- 分頁顯示含時間標記的段落，可修改文字、時間及講者，試聽指定段落，並設定講者顯示名稱。
- 設定組合須明確按下儲存才會保留；本機專案可重新開啟，包含錄音副本及保留不變的原始辨識結果。
- 可匯出純文字 TXT、含講者標籤的 TXT、SRT 及 JSON。修改文字或時間後，相關字詞時間會標示為需要重新對齊；重新對齊全部成功後才一次儲存。
- 推論在獨立工作程序執行，提供處理進度、取消及版本衝突保護；圖形介面與命令列共用 GPU 鎖，避免同時執行 GPU 工作。
- 按可用記憶體分配 GPU 及 CPU 資源。每次只載入一個轉寫模型，另以 **Qwen3-ForcedAligner-0.6B** 對齊字詞時間，並可選用 **pyannote Community-1** 區分講者。

### 選擇轉寫模型

「**錄音語言**」預設為「**廣東話**」。「**轉寫模型**」預設為「**自動選擇**」，旁邊會顯示即將使用的模型。

| 錄音語言 | 自動選擇的模型 |
| --- | --- |
| 廣東話，包括夾雜英語的錄音 | Cantonese-HK v2.1 |
| 英語、普通話或其他列出的語言 | Qwen3-ASR-1.7B |
| 自動偵測 | 由 Qwen3-ASR-1.7B 偵測語言並完成轉寫 |

如想比較兩個模型，可用同一段廣東話錄音，手動選取 **Qwen3-ASR-1.7B** 再轉寫一次。每次轉寫都會建立獨立專案。如有同名專案，清單會在名稱旁顯示所用的模型，匯出的 JSON 亦會記錄實際使用的模型。

已儲存的設定組合會保留語言和模型選項。手動指定 **Cantonese-HK v2.1** 後，如改選其他語言，模型會回復「自動選擇」。

如果不確定錄音語言，可選「自動偵測」。已知是廣東話的話，請直接選擇「廣東話」。長時間停頓或環境雜音可能導致模型產生多餘文字。程式會略過無聲部分，使用 Cantonese-HK 時亦會過濾微弱而穩定的背景聲。重要人名、數字及內容仍宜對照錄音核實。

### 系統要求

已測試環境為 **Windows、Python 3.12 及支援 CUDA 的 NVIDIA GPU**，使用 PyTorch 2.8.0 + CUDA 12.8。目前即使個別模型改用 CPU，工作程序仍要求 CUDA 可用，因此**不支援只有 CPU 的電腦**。

請預留足夠磁碟空間，存放 Python 環境、四個須另行下載的模型、來源檔案及檢閱用音訊。Cantonese-HK 額外佔用約 4.1 GB。處理速度取決於可用 GPU 記憶體及 RAM。

請安裝 FFmpeg 及 FFprobe，並將其加入 `PATH`。已測試的 Windows 解碼環境使用相容的 FFmpeg 7.1.1 shared build；也可將它放在以下位置：

```text
runtime/ffmpeg/ffmpeg-7.1.1-full_build-shared/bin/
```

選用的 TorchCodec 檔案讀取器可能遇到 Windows DLL 相容性問題。本程式的推論流程改用 FFmpeg 解碼後的音訊波形。

### 安裝

複製此儲存庫到電腦後，在其目錄開啟 PowerShell 並執行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install torch==2.8.0+cu128 torchaudio==2.8.0+cu128 --index-url https://download.pytorch.org/whl/cu128
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`requirements.txt` 固定直接依賴套件的版本；`requirements-lock.txt` 記錄完整的已測試環境。

下載講者模型前，請先完成以下步驟：

1. 使用自己的 Hugging Face 帳戶，接受 [pyannote Community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) 的存取條件。
2. 建立具有該模型存取權限的唯讀存取權杖（read token）。
3. 執行 `HuggingFace-Login.cmd`，在本機命令視窗輸入權杖。權杖只會存放在 Git 忽略的 `runtime/huggingface/`，不會寫入應用程式原始碼。
4. 執行 `Download-Models.cmd`，下載兩個轉寫模型、字詞時間對齊模型及講者區分模型。此步驟需要連接互聯網。
5. 執行 `Check-Setup.cmd`，測試 GPU 運算及依次離線載入兩個轉寫模型。

**升級現有安裝**時，如電腦已有原版模型，更新程式碼後只需下載新增的模型一次。此公開模型無須另行登入 Hugging Face。

```powershell
.\.venv\Scripts\python.exe download_models.py --only cantonese-hk
```

程式會下載指定版本的 [Koelony v2.1 Transformers 模型](https://huggingface.co/koelony/Qwen3-ASR-1.7B-Cantonese-HK/tree/0b047e88d6f3b3521874a5ba7b76b963731d1516)及所需檔案，略過重複的 ComfyUI 權重。原版模型會保留在獨立的資料夾。

此儲存庫**不包含**模型權重、FFmpeg 執行檔、憑證、錄音或逐字稿。模型是否可下載，以及受限制模型的存取權限，仍須符合上游要求。

### 啟動及停止

按兩下 **Open-Transcriber.cmd**，即可開啟 `http://127.0.0.1:7860`。如果程式已在執行，再次開啟啟動器會連接現有實例。

選擇音訊或影片檔案，確認「錄音語言」、講者設定及選填的辨識提示，再按「開始轉寫」。切換介面語言只會更改控制項的標籤，不會翻譯錄音內容。

**停止處理**會取消本程式所屬的推論工作。如要結束整個應用程式，請在啟動器的命令視窗按 **Ctrl+C**，再關閉視窗。只關閉瀏覽器頁籤不會停止伺服器。本程式不會設定 Windows 開機自動啟動工作。

編輯、設定組合、本機專案及重新對齊的詳細用法，請參閱 [UI-GUIDE.txt](UI-GUIDE.txt)。

#### 命令列

```powershell
.\.venv\Scripts\python.exe transcribe.py "C:\path\voice-memo.m4a"
.\.venv\Scripts\python.exe transcribe.py "C:\path\voice-memo.m4a" --language Cantonese --model qwen
.\.venv\Scripts\python.exe transcribe.py "C:\path\interview.wav" --language English --speakers 2 --context "MTR, Admiralty"
.\.venv\Scripts\python.exe transcribe.py "C:\path\lecture.mp4" --language auto --skip-diarization
```

命令列同樣預設使用廣東話。`--model` 可選 `auto`、`qwen` 或 `cantonese-hk`（只限廣東話）。`Transcribe.cmd` 亦提供檔案選擇視窗。結果會存放在 `Transcripts/` 下各自獨立的專案目錄。

### 編輯及私隱

原始機器辨識結果會保留在每個專案的 `original/` 目錄。已儲存的更正會用於目前的匯出版本。修改文字或時間後，JSON 會以 `words: null` 及 `needs_realign` 表示字詞時間需要更新，直至按下**更新字詞時間**並成功完成對齊。失敗或取消不會刪除已儲存的更正；版本檢查可防止舊瀏覽器頁籤覆寫較新的修改。

完成設定後，推論流程會以離線模式執行。介面只監聽 `127.0.0.1`，並停用公開分享及分析功能。檔案服務只允許存取專案及快取檔案，並封鎖模型、憑證及 Python 環境目錄。專案及明確儲存的設定組合只保留在本機，可能包含敏感文字，因此已設定為由 Git 忽略。

### 測試及驗證

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

自動化測試採用模擬物件及隔離的子程序，不會下載模型或實際執行 GPU 推論。測試涵蓋模型選擇、錄音語言及辨識提示傳遞、設定組合、匯出、編輯、工作復原、取消及 GPU 鎖定機制。

另一次瀏覽器整合測試使用長度為 67.542 秒的合成雙講者英語錄音，驗證講者標籤、跨段時間標記、編輯、匯出及重新對齊。本機測試錄音及驗證紀錄不會上載至此儲存庫。

兩個轉寫模型亦使用相同的廣東話 M4A 檔案進行測試，錄音取自 [FLEURS 香港廣東話樣本](https://huggingface.co/datasets/FluidInference/fleurs-full/tree/main/yue_hant_hk)。測試包括自動選擇及手動指定模型、英文詞彙提示、重新開啟專案、編輯及重新對齊。

介面亦已檢查兩種語言及主題、窄視窗、200% 版面縮放、鍵盤焦點、輸入法組字按鍵事件、減少動態效果、文字對比，以及兩個頁籤同時修改時的版本衝突處理。

### 功能範圍及上游專案

V1 只支援編輯現有段落，不包含段落分割／合併、波形編輯、批次處理、摘要或翻譯。自動講者代號不代表已辨識出真人身分。

- [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR)
- [Koelony Cantonese-HK v2.1](https://huggingface.co/koelony/Qwen3-ASR-1.7B-Cantonese-HK)
- [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B)
- [pyannote.audio](https://github.com/pyannote/pyannote-audio)
- [Gradio](https://github.com/gradio-app/gradio)

本程式是整合上述專案的獨立應用程式。上游套件及模型權重仍受各自的授權及存取條件規管，本儲存庫不會重新分發它們。目前尚未為本應用程式的原始碼選定授權條款。

[返回頂部 / Back to top](#top)
