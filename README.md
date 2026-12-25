<a id="top"></a>

# Qwen Transcriber 2.0 · 本機語音轉寫

[English](#english) · [繁體中文](#traditional-chinese) · [User guide / 使用指南](UI-GUIDE.txt) · [Verification / 驗證紀錄](docs/verification.md)

<a id="english"></a>

## English

Transcribe a voice memo, interview, class, podcast or video on your own computer. Open a file or record from your microphone, review the words against the audio, then export a corrected transcript. The browser workspace runs locally in English or Traditional Chinese. It works offline after setup.

**Windows with NVIDIA CUDA** is the tested configuration. **Apple Silicon** is a preview using MLX. The Mac dependencies and adapter contracts have been checked from Windows. Native execution and audio capture still need testing on a physical Mac.

![English workspace with Cantonese and Automatic selected](docs/images/preview-en.png)

### Start here

Already installed? Open **Open-Transcriber.cmd** on Windows or **Open-Transcriber.command** on Mac. The launcher starts the local server at `http://127.0.0.1:7860`. Launching again opens the running instance.

1. Choose **New transcription** and drop one or more files, or choose **Record**. iPhone Voice Memos in M4A and videos in MOV are supported when FFmpeg can decode their audio.
2. Check **Spoken language**. The default is **Cantonese**. **Automatic** selects Cantonese-HK for explicit Cantonese and multilingual Qwen3-ASR-1.7B for all other choices, including Auto-detect.
3. Leave **Separate speakers** on for anonymous labels if Community-1 is installed. Enter a known count or leave it blank. Turn the switch off for a single voice or to skip Community-1.
4. Type names and vocabulary into **Recognition hints**, for example `Alice Chan, HKEX, annual results`. Choose **Start transcription**. For several recordings, choose settings per file or **Apply settings to all**.
5. Review the waveform and timestamped sections. Choose **Save edits**, then **Export**. Use **Project details → Transcribe again** to try another model on the same recording. Each run creates a separate project. In **Projects**, select two results and choose **Compare two**.

**Stop job** cancels the current worker. **Pause queue** lets that job finish and holds the rest. **Quit** shuts down the local app and its workers. You can also press Ctrl+C in the launcher console. Closing the browser tab leaves the server running. Microphone capture ends when the recording tab closes.

### Models and language

| Model | Intended use | Windows download | Mac download |
| --- | --- | ---: | ---: |
| [Cantonese-HK v2.1](https://huggingface.co/koelony/Qwen3-ASR-1.7B-Cantonese-HK) | Hong Kong Cantonese, including English words | 4.1 GB | [2.5 GB, MLX 8-bit](https://huggingface.co/AFewWordsFromLeo/Qwen3-ASR-1.7B-Cantonese-HK-MLX-8bit) |
| [Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) | Multilingual speech, Auto-detect or a Cantonese comparison | 4.7 GB | 2.5 GB |
| [Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) | Optional smaller recognizer | 1.9 GB | 1.0 GB |
| [Whisper large-v3](https://huggingface.co/openai/whisper-large-v3) | Optional alternative recognizer | 3.1 GB | 3.1 GB |
| [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) | Word or character times after recognition | 1.8 GB | 1.3 GB |
| [pyannote Community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) | Optional speaker separation, requires access approval | 33 MB | 33 MB |

Sizes are rounded from the files in the [pinned catalog](model_catalog.json). The two 0.6B models have different jobs. The smaller recognizer and Whisper are downloaded only when selected for installation. **Models** shows the repository, revision, size and availability. Use **Verify** for an offline integrity check, **Repair** to fetch fresh files or **Load** to warm a recognizer for live drafts. A warm model unloads after five idle minutes or before a full transcription. The UI, command line and word realignment share the inference lock.

There are 30 spoken-language choices plus Auto-detect. Word alignment supports **Cantonese, Mandarin Chinese, English, French, German, Italian, Japanese, Korean, Portuguese, Russian and Spanish**. Other languages retain the text and approximate sections. Approximate timings are marked, with word data and subtitle export withheld. If the language was detected incorrectly, choose the language explicitly and transcribe again.

Each Qwen audio chunk receives your exact hints. The Windows adapter uses `context` and MLX uses `system_prompt`. Whisper uses its own prompt tokenizer and has a shorter limit. Hints help recognize spoken words. They do not request summaries, translation, or rewritten minutes.

**HK Traditional** converts Cantonese character forms while retaining the original wording. **Original recognition** turns conversion off. Review proposed spellings, glossary matches, Jyutping and spoken alternatives individually. Listen before accepting. A formal sentence such as 「我們明天不能出席」 remains formal unless you approve changes. Recognition and speaker labels can be wrong, especially with overlapping speech, names, background noise and long pauses.

### Install or update

Use a writable folder and **Python 3.12**. Keep the existing `Transcripts`, `models` and `runtime` folders when upgrading. Quit the old app and back up your projects before replacing application files. The first write to an older project saves its prior manifest as `project.v1.json`. Setup uses the network for dependencies and the [Noto Sans HK font and license](https://github.com/google/fonts/tree/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/notosanshk). Model downloads are separate.

#### Windows

Use 64-bit Windows, an NVIDIA GPU with a CUDA 12.8 compatible driver and FFmpeg with ffprobe on PATH. The existing shared FFmpeg build under `runtime/ffmpeg/ffmpeg-7.1.1-full_build-shared/bin/` also works. The runner needs CUDA even if low free memory requires partial CPU offload. Allow about 11 GB for the standard model files, plus the Python environment, source copies, review audio and exports.

Run in PowerShell from the repository folder.

```powershell
.\Setup.cmd
.\Download-Models.cmd --only core
.\Open-Transcriber.cmd
```

Setup uses the official PyTorch CUDA index followed by [the Windows lock](requirements-lock.txt). `core` installs the two standard recognizers and aligner. For an existing installation, run Setup to install new dependencies. Verify existing models before downloading them again.

#### Apple Silicon preview

Use native arm64 Python 3.12 on macOS 15 or newer with at least 16 GB of unified memory. Install FFmpeg and ffprobe first. With Homebrew, use `brew install python@3.12 ffmpeg`. The [Mac lock](requirements-mac-lock.txt) uses MLX Audio for Qwen, MLX Whisper for Whisper, and PyTorch on CPU for pyannote.

```bash
bash Setup.command
./Download-Models.command --only core
./Open-Transcriber.command
```

Setup makes the launchers executable. When updating between platforms, install the matching environment and model files separately on each computer. Use a portable project to move work.

#### Enable speaker labels

1. Accept the [Community-1 access conditions](https://huggingface.co/pyannote/speaker-diarization-community-1) in your own Hugging Face account.
2. Create a [read-only token](https://huggingface.co/settings/tokens) with access to the approved model. Open **HuggingFace-Login** using the extension for your platform and paste it into the local prompt. The token is stored under `runtime/huggingface/`. Keep it private.
3. Choose **Models → Speaker separation → Download** or run **Download-Models** with `--only pyannote`. Running the downloader without arguments installs the standard recognizers, aligner and Community-1.
4. Run **Check-Setup** to perform a GPU calculation and load installed models sequentially offline. Missing optional recognizers do not block the standard installation.

### Review, export and transfer

- **Record** asks for microphone access after a click. A live draft may lag. Pause and continue as needed. Stop to transcribe the whole recording with your selected settings. After interruption, recover acknowledged audio from Record and check the end.
- **Queue** runs one recording at a time. Reorder or remove waiting items, inspect diagnostics, stop a job or resume from compatible checkpoints. A restarted server leaves pending work paused. Refreshing the browser reconnects to running work.
- **Editor** has 50 sections per page, waveform navigation, synchronized words, speed and repeat, bounded previews, find and replace, split and merge, speaker management, undo, redo, drafts and saved revision history. Sections must be chronological, non-overlapping and at most 180 seconds.
- Editing text or time makes word times stale. Speaker changes preserve them. JSON uses `words: null` and lists `needs_realign` until **Update word timestamps** succeeds. Cancelling leaves the saved corrections intact. A stale browser tab cannot overwrite a newer revision.
- **Export** offers plain TXT, speaker TXT, DOCX, searchable PDF, XLSX, SRT, WebVTT, JSON and `.qwenproj`. Multiple selections download together as a ZIP. Choose a filename, document title, heading language and applicable speaker/time options. Use **Save as** where the browser supports it.
- **Portable project** imports as a new independent project. Review audio, hints and glossary are opt-in. The original text and speaker names are included. Relink a matching recording to restore playback and realignment if you omitted audio. This is a one-way copy. Revisions on two computers do not synchronize.

### Privacy and storage

The server listens on `127.0.0.1` only. Public sharing and analytics are disabled. The browser sends the recording to the local app. Inference uses local model files. Setup, sign-in, downloads and repairs need network access.

`Transcripts/<project-id>/` contains the source copy, review WAV where available, settings, original recognition, saved revisions and local output files. Review audio uses about 115 MB per hour. `runtime/` holds local caches, queue state, recordings awaiting recovery, logs, presets, glossary and credentials. Interface preferences and optional recovery drafts stay in the current browser profile. These files are local and unencrypted. Keep the installation folder private. Review JSON and portable exports for sensitive speech, original wording and speaker names before sharing. Only explicitly chosen hints, glossary and portable audio are added to shared exports.

### Command line

The Windows examples also work on Mac with `.venv/bin/python` in place of `.\.venv\Scripts\python.exe`.

```powershell
.\.venv\Scripts\python.exe transcribe.py "memo.m4a" "interview.mov" --context "HKEX, FKP" --export docx,pdf,xlsx
.\.venv\Scripts\python.exe transcribe.py "memo.m4a" --model qwen --skip-diarization
.\.venv\Scripts\python.exe transcribe.py "panel.wav" --language English --speakers 2 --export srt,vtt
.\.venv\Scripts\python.exe transcribe.py --resume PROJECT_ID
.\.venv\Scripts\python.exe transcribe.py --export-project PROJECT_ID --export qwenproj --include-audio
.\.venv\Scripts\python.exe check_setup.py --load-models --verify
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

`--model` accepts `auto`, `cantonese-hk`, `qwen`, `qwen-0.6b` and `whisper-large-v3`. `--language auto` enables language detection. `--script original` preserves unconverted output. Use the same `--output-dir` to reopen CLI projects stored outside the default folder. An export uses a unique filename in its `Exports` directory. The CLI format names are `txt,speakers,docx,pdf,xlsx,srt,vtt,json,qwenproj`.

[Back to top](#top)

<a id="traditional-chinese"></a>

## 繁體中文

在自己的電腦上將語音備忘錄、訪問、課堂錄音、Podcast 或影片轉成文字。可以匯入檔案，亦可用麥克風錄音。對照聲音修訂逐字稿後，即可匯出所需格式。介面支援繁體中文、英文及淺色／深色外觀。完成安裝及模型下載後，可離線使用。

**Windows 配合 NVIDIA CUDA** 已在實機測試。**Apple Silicon 版本為預覽版**，採用 MLX。在 Windows 上已檢查 Mac 套件相依性和模型介面的參數，仍須在 Mac 實機驗證轉寫及錄音。

![繁體中文深色介面，預設廣東話及自動選擇模型](docs/images/preview-zh.png)

### 快速開始

已安裝的用戶可在 Windows 雙擊 **Open-Transcriber.cmd**，或在 Mac 開啟 **Open-Transcriber.command**。程式會在 `http://127.0.0.1:7860` 開啟本機介面。再次執行啟動檔可連回現有程式。

1. 進入「**新增轉寫**」，拖入一個或多個檔案，或選擇「**錄音**」。支援 iPhone 語音備忘錄常用的 M4A 和影片常用的 MOV，實際能否讀取視乎 FFmpeg 支援的音訊編碼。
2. 「**錄音語言**」預設為「廣東話」。「**自動選擇**」會在指定廣東話時使用 Cantonese-HK，其餘語言和「自動偵測」則使用多語言 Qwen3-ASR-1.7B。
3. 安裝 Community-1 後，可開啟「**區分講者**」並輸入已知人數。留空可自動偵測。只有一位講者或尚未安裝講者模型時，可關閉這個選項。
4. 在「**辨識提示**」填寫人名、縮寫、詞彙或背景，例如「陳美玲、港交所、全年業績」。選擇「**開始轉寫**」。多個檔案可分別設定，亦可選擇「套用至所有檔案」。
5. 對照波形及時間標記檢閱逐字稿，然後「**儲存修改**」及「**匯出**」。在「專案詳情」選擇「重新轉寫」，可以同一錄音試用另一個模型。每次都會建立獨立專案。在「專案」勾選兩項即可並排比較。

「**停止工作**」只取消目前工作。「**暫停佇列**」會讓目前工作完成，其他工作則暫停。按「**結束**」可關閉本機程式和背景工作，也可在啟動視窗按 Ctrl+C。只關閉瀏覽器分頁，伺服器仍會運作。關閉錄音分頁則會停止擷取麥克風聲音。

### 模型及語言

| 模型 | 用途 | Windows 下載量 | Mac 下載量 |
| --- | --- | ---: | ---: |
| [Cantonese-HK v2.1](https://huggingface.co/koelony/Qwen3-ASR-1.7B-Cantonese-HK) | 香港廣東話及中英夾雜的錄音 | 4.1 GB | [2.5 GB，MLX 8-bit](https://huggingface.co/AFewWordsFromLeo/Qwen3-ASR-1.7B-Cantonese-HK-MLX-8bit) |
| [Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) | 多語言、自動偵測、比較廣東話結果 | 4.7 GB | 2.5 GB |
| [Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) | 可選的較小型辨識模型 | 1.9 GB | 1.0 GB |
| [Whisper large-v3](https://huggingface.co/openai/whisper-large-v3) | 可選的另一款辨識模型 | 3.1 GB | 3.1 GB |
| [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) | 辨識後將字詞對應至錄音時間 | 1.8 GB | 1.3 GB |
| [pyannote Community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) | 可選的講者分離功能，須先獲授權 | 33 MB | 33 MB |

下載量按[已指定版本的檔案清單](model_catalog.json)估算。兩個 0.6B 模型用途不同。小型辨識模型和 Whisper 只會在你選擇安裝時下載。「模型」頁會顯示來源、版本、大小及狀態。可離線「驗證」檔案，或按「修復」重新下載。按「載入」可為即時草稿預載模型。閒置五分鐘或開始完整轉寫時，程式會自動卸載。介面、命令列和字詞對齊共用同一把運算鎖，依次執行。

提供 30 種指定語言及「自動偵測」。字詞時間對齊支援 **廣東話、普通話、英語、法語、德語、意大利語、日語、韓語、葡萄牙語、俄語和西班牙語**。其他語言會保留文字並標示約略段落時間，不提供字詞時間或字幕匯出。如偵測錯誤，請指定正確語言後重新轉寫。

程式會把完整的辨識提示傳到每個 Qwen 音訊片段。Windows 使用 `context`，MLX 使用 `system_prompt`。Whisper 使用本身的提示編碼，長度限制較短。提示有助辨識錄音中的詞語，不能要求摘要、翻譯或改寫紀錄。

「**香港繁體**」會轉換廣東話字形，保留原來用詞。選擇「保留原始辨識結果」可關閉轉換。用詞、詞彙表、粵拼相同或相近的建議均須逐項確認。可先試聽再決定是否接受。例如「我們明天不能出席」會保留原有書面語，除非你確認修改。多人同時說話、人名、背景雜音和長時間停頓均可能影響準確度。

### 安裝或更新

請使用可寫入的資料夾及 **Python 3.12**。升級前先結束舊程式並備份專案。替換程式檔案時保留 `Transcripts`、`models` 及 `runtime` 資料夾。首次寫入舊版專案時，程式會將原有專案資料備份至 `project.v1.json`。安裝套件和 [Noto Sans HK 字型及授權文件](https://github.com/google/fonts/tree/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/notosanshk)需要網絡連線。模型另行下載。

#### Windows

需要 64 位元 Windows、支援 CUDA 12.8 的 NVIDIA 顯示卡驅動程式，以及 PATH 內的 FFmpeg 和 ffprobe。亦可使用放在 `runtime/ffmpeg/ffmpeg-7.1.1-full_build-shared/bin/` 的現有共用版本。即使部分運算因顯示記憶體不足而交由 CPU 處理，程式仍需 CUDA。標準模型約佔 11 GB，另須預留 Python 環境、錄音副本、播放音訊及匯出檔案所需空間。

在專案資料夾開啟 PowerShell 執行以下指令。

```powershell
.\Setup.cmd
.\Download-Models.cmd --only core
.\Open-Transcriber.cmd
```

安裝程式先從 PyTorch 官方 CUDA 套件庫安裝，再使用 [Windows 鎖定版本清單](requirements-lock.txt)。`core` 包含兩個標準辨識模型及字詞對齊模型。如屬升級，可先執行 Setup 安裝新增套件，然後驗證現有模型。

#### Apple Silicon 預覽版

需要 macOS 15 或以上、原生 arm64 Python 3.12 及最少 16 GB 統一記憶體。先安裝 FFmpeg 和 ffprobe。如使用 Homebrew，可執行 `brew install python@3.12 ffmpeg`。[Mac 鎖定版本清單](requirements-mac-lock.txt)採用 MLX Audio 執行 Qwen、MLX Whisper 執行 Whisper，講者分離則由 PyTorch 在 CPU 執行。

```bash
bash Setup.command
./Download-Models.command --only core
./Open-Transcriber.command
```

Setup 會為啟動檔設定執行權限。跨平台工作時，請在兩部電腦分別安裝相應的環境及模型，再使用可攜式專案傳送逐字稿。

#### 啟用講者標籤

1. 使用自己的 Hugging Face 帳戶接受 [Community-1 使用條款](https://huggingface.co/pyannote/speaker-diarization-community-1)。
2. 建立可讀取已獲批准模型的[唯讀權杖](https://huggingface.co/settings/tokens)。執行所屬平台的 **HuggingFace-Login**，只在本機提示中貼上權杖。權杖儲存於 `runtime/huggingface/`，請妥善保管。
3. 在「模型 → 講者分離」選擇「下載」，或以 `--only pyannote` 執行 **Download-Models**。不加參數會下載標準辨識模型、對齊模型及 Community-1。
4. 執行 **Check-Setup**，離線檢查 GPU 運算並逐一載入已安裝的模型。未安裝可選的辨識模型不會影響標準設定。

### 檢閱、匯出及轉移

- **錄音**會在按下相關按鈕後才要求麥克風權限。即時草稿可能稍有延遲。可暫停及繼續，停止後會按所選設定重新轉寫整段錄音。如錄音中斷，可在「錄音」復原已確認儲存的聲音，並檢查末段是否完整。
- **工作佇列**每次處理一個錄音。可調整等候次序、移除項目、檢視診斷記錄、停止或從相符的進度繼續。重新啟動伺服器後，等候中的工作會暫停。重新整理分頁可連回正在進行的工作。
- **編輯器**每頁顯示 50 段，提供波形跳轉、字詞同步、調速、重複、試聽、搜尋及取代、分割及合併段落、管理講者、復原、重做、草稿及修訂記錄。段落必須按時間排序，不得重疊，每段最長 180 秒。
- 修改文字或時間後，字詞時間須重新對齊。更改講者可保留原有時間。成功更新前，JSON 以 `words: null` 及 `needs_realign` 列出有待更新的段落。取消不會刪除已儲存的更正。舊分頁無法覆寫較新的修訂版本。
- **匯出**提供純文字 TXT、講者 TXT、DOCX、可搜尋 PDF、XLSX、SRT、WebVTT、JSON 及 `.qwenproj`。同時選取多個格式會以 ZIP 下載。可設定檔案名稱、文件標題、標題語言及適用的講者和時間選項。部分瀏覽器支援「另存新檔」。
- **可攜式專案**會匯入為獨立新專案。預設不包含音訊、提示和詞彙表，但會保留原始文字及講者姓名。如未附音訊，可重新連結相符的錄音以恢復播放及字詞對齊。兩部電腦的修改不會自動同步。

### 私隱及儲存

程式只監聽 `127.0.0.1`，並停用公開分享及分析功能。瀏覽器只會將錄音交給本機程式。推論使用本機模型。安裝、登入、下載和修復需要網絡連線。

`Transcripts/<專案識別碼>/` 儲存錄音副本、適用的播放 WAV、設定、原始辨識結果、修訂版本和本機輸出檔。播放音訊每小時約佔 115 MB。`runtime/` 包括快取、佇列、待復原的錄音、記錄、預設組合、詞彙表和登入資料。介面偏好及可選的復原草稿保留在現時瀏覽器設定檔內。這些本機檔案未經加密，請妥善保管。分享 JSON 或可攜式專案前，請核對敏感內容、原文及講者姓名。提示、詞彙表及可攜式專案的音訊須另行勾選才會加入。

### 命令列

在 Mac 可將下列 `.\.venv\Scripts\python.exe` 改為 `.venv/bin/python`。

```powershell
.\.venv\Scripts\python.exe transcribe.py "memo.m4a" "interview.mov" --context "港交所、陳美玲" --export docx,pdf,xlsx --heading-language zh-Hant
.\.venv\Scripts\python.exe transcribe.py "memo.m4a" --model qwen --skip-diarization
.\.venv\Scripts\python.exe transcribe.py "panel.wav" --language English --speakers 2 --export srt,vtt
.\.venv\Scripts\python.exe transcribe.py --resume PROJECT_ID
.\.venv\Scripts\python.exe transcribe.py --export-project PROJECT_ID --export qwenproj --include-audio
.\.venv\Scripts\python.exe check_setup.py --load-models --verify
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

`--model` 支援 `auto`、`cantonese-hk`、`qwen`、`qwen-0.6b` 及 `whisper-large-v3`。`--language auto` 自動偵測錄音語言。`--script original` 保留原始字形。若曾使用 `--output-dir`，請以相同路徑重新開啟該命令列專案。匯出結果會以獨立檔名存入 `Exports`。格式參數為 `txt,speakers,docx,pdf,xlsx,srt,vtt,json,qwenproj`。

## Upstream projects · 上游專案

[Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR) · [pyannote.audio](https://github.com/pyannote/pyannote-audio) · [Gradio](https://github.com/gradio-app/gradio) · [MLX Audio](https://github.com/Blaizzy/mlx-audio) · [MLX Whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper) · [OpenCC](https://github.com/BYVoid/OpenCC) · [PyCantonese](https://pycantonese.org/)

This is an independent integration. The repository excludes weights, recordings, transcripts, credentials and bundled Python or FFmpeg binaries. Upstream packages, fonts and models retain their own licenses and access terms. No application source license has been selected.

本程式獨立整合上述專案。儲存庫不包含模型權重、錄音、逐字稿、登入資料、Python 環境或 FFmpeg 執行檔。上游套件、字型和模型各有其授權及存取條件。本程式的原始碼尚未選定授權條款。

[返回頂部 / Back to top](#top)
