# TARS LiteLLM gateway

這是一個可以獨立部署的語言模型閘道：官方 LiteLLM 加上 TARS 的思考強度規則與每位使用者的每日 token 上限。**模型、供應商金鑰、端點、
價格都在 LiteLLM 的 Admin UI 管理**；呼叫端（pwc_tars、LibreChat 或其他客戶的系統）只拿到網址和
virtual key，不負責它的部署與啟動。

這個目錄放在 LiteLLM 的 fork 裡，但映像以**官方映像**為底，不從這個 repo 的原始碼建置；
真的需要改 LiteLLM 原始碼時，才改成從原始碼建置（見「升級 LiteLLM」最後一段）。

| 檔案 | 用途 |
|---|---|
| `Dockerfile` | 官方映像（digest 釘死）＋ `hooks/`、`config.yaml`，建置時跑 `check.py` |
| `hooks/tars_hooks.py` | LiteLLM callback：依模型的 `model_info.tars.thinking` 改寫每個請求的思考參數；依使用者的 `tpd_limit` 擋下當日超量的呼叫 |
| `hooks/tars_daily_tokens.py` | 每日 token 上限的計數與判斷（不依賴 LiteLLM，可單獨測試） |
| `hooks/tars_reasoning_policy.py`、`tars_model_config.py` | 思考強度規則本身。**閘道是規則的權威**，呼叫端只能請求強度 |
| `hooks/tars_policy.py`、`tars_reasoning.py` | 讀出模型的規則、依路徑與供應商改寫請求 |
| `check.py` | 建置時檢查 hook 依賴的 LiteLLM 介面還在、改寫結果正確 |
| `rebrand.py`、`assets/` | 建置時把 Admin UI 顯示的 LiteLLM 改成 TARS-LLM，換上 TARS 的 logo 與 favicon |
| `tests/` | hook 與規則的單元測試 |
| `docker-compose.yml`、`.env.example` | 部署機只需要這兩個檔案 |
| `dev.sh` | 本機開發（conda）啟動：先 `rebrand.py` 再起 LiteLLM，見「本機開發」 |
| `DATABASE.md` | 建立、搬遷、驗證閘道資料庫的操作步驟（可直接複製的指令） |

## 呼叫端需要知道的

- **網址**：`http://<host>:4000`（各家原生路徑，見下方「呼叫方式」）。
- **virtual key**：管理員用 master key 發的（見「部署」第 4 步），呼叫端不會拿到 master key。
- **服務是否正常**（不需要 key）：
  - `GET /health/liveliness`：程序活著（映像的 healthcheck 用這個）。
  - `GET /health/readiness`：已連上資料庫、可以服務。呼叫端判斷「閘道有沒有起來」用這個。
- **模型清單與設定**：`GET /model/info`（帶 virtual key）。每個模型的 `model_info.tars` 是 TARS 的設定。

閘道停擺時，所有經由它的模型都不能用，沒有直連供應商的退路，請以正式服務等級部署（見「部署」）。

## 新增或修改模型

在 Admin UI 的 Models 新增模型：

- **Public Model Name** 就是呼叫端看到的模型名稱。TARS 的命名慣例：Vertex AI 的 Gemini 名稱帶
  `(enterprise)`，Gemini API 的 Gemma 帶 `(cloud)`。
- **金鑰**選 Credentials 裡的憑證。
- **自架模型（vLLM）的 `api_base` 填在模型上，不要放在憑證裡**：呼叫端讀不到憑證內容，需要這個位址做健康檢查。
- 自訂價格填在模型的價格欄位（存在 `litellm_params`；只放在 `model_info` 的價格會被 LiteLLM 內建價目表蓋掉）。
  上下文長度（`max_input_tokens`）、是否支援圖片（`supports_vision`）、用途（`mode`：`chat`、
  `audio_transcription`、`image_generation`、`embedding`）用 LiteLLM 自己的欄位。
- TARS 的設定放在 Model Info JSON 的 `tars` 區塊：

  ```json
  {
    "tars": {
      "display_name": "快速模型",
      "thinking": {
        "supported": true, "mode": "toggleable",
        "levels": ["off", "low", "medium", "high"], "default": "off", "max_level": "high",
        "admin_enabled": true, "user_configurable": true
      },
      "tools_api": "responses"
    }
  }
  ```

  | `tars` 欄位 | 誰讀 | 用途 |
  |---|---|---|
  | `thinking` | 閘道（本目錄的 hook） | 思考強度規則，見下方「思考強度」 |
  | `display_name`、`description` | 呼叫端 | 選單顯示名稱與描述 |
  | `enabled` | 呼叫端 | `false` 時呼叫端不列出此模型（LiteLLM 仍保留） |
  | `default` | 呼叫端 | `true` 的模型是新對話與新增 Agent 先選好的預設模型。只取一個，且必須啟用中、能對話、access group 有 `all-users`；TARS 模型管理頁的星號寫的就是這個欄位（沒有 `tars` 區塊的模型會因此多出區塊，開始受思考規則控管） |
  | 其他鍵（`tools_api`、`supports_temperature`、`embedding_dims`…） | 呼叫端 | 各呼叫端自己的模型設定，閘道不讀 |

  **有 `tars` 區塊（即使是 `{}`）的模型才受思考規則控管**；沒有的模型 hook 不處理，呼叫端送什麼就是什麼。

## 呼叫方式

| 供應商 | 路徑 | `model` |
|---|---|---|
| Claude | `POST /v1/messages` | `claude-sonnet-4-6` |
| Gemini / Vertex（enterprise） | `POST /v1beta/models/{model}:generateContent`（串流 `:streamGenerateContent?alt=sse`） | `gemini-3.6-flash`、`gemini-3.8-flash (enterprise)` |
| OpenAI / Azure / DeepSeek / vLLM | `POST /v1/chat/completions`、`/v1/responses` | `gpt-6-luna`、`Qwen3.6-35B-A3B` |

驗證一律 `Authorization: Bearer <virtual key>`（Anthropic SDK 用 `x-api-key` 也可）。
每個請求都要帶使用者與來源，用量才分得出人：

- 使用者：header `x-litellm-customer-id: <呼叫端的使用者 id>`（每條路徑都認；OpenAI 路徑也可用 body 的 `user`）
- 來源：header `x-litellm-tags: app=<呼叫端名稱>`（例如 `app=librechat`、`app=tars`）

### 思考強度

呼叫端用 header `x-tars-reasoning-effort: off|minimal|low|medium|high|xhigh|max` 表達想要的強度；
OpenAI 路徑沒帶 header 時讀 `reasoning_effort` / `reasoning.effort`。hook 會：

1. 用 `tars_reasoning_policy` 解讀模型的 `model_info.tars.thinking`，決定實際強度：不能由使用者調整、
   或要求不在允許清單內 → 用預設值；always_on 模型不能關。
2. 刪掉呼叫端自己帶的思考參數（`reasoning_effort`、`thinking`、`output_config.effort`、`thinkingConfig`…），
   改寫成該路徑、該供應商的原生參數。

沒有可用強度的模型（例如 always_on 但被管理員關閉）回 400。

規則只有閘道這一份說了算。pwc_tars 自己還留著一份同源的規則，只用來決定它的介面要列出哪些強度；
改規則時先改這裡，pwc_tars 的介面需要跟著變時再同步過去。

## 每位使用者的權限與額度

「使用者」就是請求帶的 `x-litellm-customer-id`，在 LiteLLM 是 customer（Admin UI 的 Customers，或
`POST /customer/new`）。下列設定都在 LiteLLM 管理，閘道在呼叫進來時檢查，所有呼叫端一起受限：

| 設定 | 放在哪裡 | 超過時 |
|---|---|---|
| 可用模型 | customer 的 `models` | 403 `customer_model_access_denied` |
| 金額預算 | customer 的 `max_budget`，或它的 budget（`budget_id`）的 `max_budget` ＋ `budget_duration`（如 `1d`） | 429 `budget_exceeded` |
| 每分鐘 token、請求數 | budget 的 `tpm_limit`、`rpm_limit` | 429 |
| **每日 token** | budget 的 `tpd_limit` | 429，訊息含用量與重置時間，header `retry-after` |
| 沒登記的使用者的預設預算 | virtual key 的 `metadata.end_user_budget_id` | 同上，各人各自計算 |

金額超額回 429 是 `config.yaml` 的 `budget_exceeded_status_code` 設的。LiteLLM 預設回 422，LangChain JS 會把它當成
可重試的錯誤（LibreChat 的 OpenAI 端點要重試 18 次、約 99 秒才顯示錯誤），pwc_tars 也認不出是額度用盡。

每日 token 上限是這個閘道補上的：LiteLLM 會存 `tpd_limit` 並帶在每個請求上，但只有批次 API 會檢查它。
`DailyTokenLimitHook` 在一般呼叫（chat、responses、messages、generateContent、embedding…）前檢查：

- 「一天」是 **UTC 日期**（台北時間早上 8 點換日），與 LiteLLM 的每日用量表 `LiteLLM_DailyEndUserSpend` 一致。
- 用量 = 輸入 + 輸出 token。閘道重啟後從那張表讀回當天的用量；之後每 60 秒再讀一次，取「表上的數字」
  與「本程序看到的數字」較大者，所以多個閘道實例之間最多落後一次寫入的間隔。
- 用量在呼叫結束後才計入，超過上限後可能再放行一、兩次才擋；金額預算也是如此。
- 讀不到用量表時不擋呼叫，只依本程序看到的數字判斷。

已知不會生效的設定：customer 的 `blocked`（只有 LiteLLM 企業版的 `blocked_user_check` 會檢查）。要停用一位
使用者，請把它的預算設成 0 或 `models` 設成它用不到的清單。沒登記的 customer id 會照常放行，有用量時
LiteLLM 會自動建立它的 customer 紀錄。

用一把共用 virtual key 加 customer header 時，單一請求無法歸到 team：群組層級的設定要由呼叫端展開到每位
成員的 customer（共用同一個 budget 是每人各自計算，不是共用一個池），或改成每個群組發一把 key。

## 用呼叫端的帳號登入 Admin UI

Admin UI 可以改用呼叫端的帳號登入（LiteLLM 的通用 OIDC 登入），不必另外發帳密。呼叫端要提供授權頁、token 與
userinfo 三個位址，並**事先把它的使用者與群組建成 LiteLLM 的使用者與 team**（`/user/new`、`/team/new`、
`/team/member_add`，使用者 id 與 userinfo 的 `sub` 相同）。TARS 兩端都已內建：LibreChat 是登入來源
（`/litellm/sign-in`、`/api/tars/litellm/token`、`/api/tars/litellm/userinfo`），pwc_tars 每 5 分鐘同步人員與群組
（`apps/services/litellm_gateway/accounts.py`，需要 sys_config `KEY_LITELLM_ADMIN_KEY`）。

在 `.env` 設定（範例見 `.env.example`），重啟後登入頁會出現 SSO 登入：

| 變數 | 值 |
|---|---|
| `PROXY_BASE_URL` | 瀏覽器連到閘道的位址（如 `https://llm.example.com`）；登入後導回 `<PROXY_BASE_URL>/sso/callback` |
| `GENERIC_CLIENT_ID` | 與 LibreChat `tars.litellm.signIn.clientId` 相同（預設 `tars-llm`） |
| `GENERIC_CLIENT_SECRET` | 與 LibreChat 的 `TARS_LITELLM_SSO_SECRET` 相同，至少 32 字元（`openssl rand -hex 32`） |
| `GENERIC_AUTHORIZATION_ENDPOINT` | `<LibreChat 對外位址>/litellm/sign-in`（瀏覽器開的頁面） |
| `GENERIC_TOKEN_ENDPOINT` | `<閘道連得到的 LibreChat 位址>/api/tars/litellm/token` |
| `GENERIC_USERINFO_ENDPOINT` | `<閘道連得到的 LibreChat 位址>/api/tars/litellm/userinfo` |
| `GENERIC_USER_ID_ATTRIBUTE` | `sub`（呼叫端的使用者 id） |
| `GENERIC_USER_DISPLAY_NAME_ATTRIBUTE` | `name` |
| `GENERIC_USER_EMAIL_ATTRIBUTE` | `email` |
| `AUTO_REDIRECT_UI_LOGIN_TO_SSO` | `true`：登入頁直接轉到 SSO，不顯示帳密表單（選填） |

登入只認人，不帶角色與群組：一個人是管理員還是只能檢視、屬於哪些 team，都以同步寫進 LiteLLM 的資料為準
（pwc_tars 的管理員是 `proxy_admin`，其他人是 `internal_user_viewer`，不能自己發 key：自己發的 key 不受 customer
的模型權限與額度限制）。team 的 `models` 是該群組的 access group（`all-users`、`group:<群組名稱>`），只對掛在
team 下的 key 生效；經共用 key 加 customer header 進來的呼叫仍以上一節的 customer 設定為準。

- **登入前使用者必須已存在。** 官方免費版在登入當下最多只會自動建立 5 位使用者，之後回 403
  `SSO for more than 5 users requires a LiteLLM Enterprise license`；已存在的使用者不受這個限制，所以靠同步
  先建好。剛在呼叫端新增的帳號要等下一次同步（最多 5 分鐘）才能登入。
- `UI_USERNAME`／`UI_PASSWORD` 仍可登入（登入頁的帳密表單，或 `/fallback/login`），呼叫端連不上時用它。設了
  `AUTO_REDIRECT_UI_LOGIN_TO_SSO=true` 後登入頁不再顯示帳密表單，只剩 `/fallback/login`。
- 指派 team 管理員、SCIM 是企業版功能，同步不會用到。

## 建置映像

版號 `<LiteLLM 版本>-tars.<n>`：只改本目錄的檔案時 `n` 加一，換 LiteLLM 版本時從 `tars.1` 重新算。
在 repo 根目錄：

```bash
VERSION=1.110.4-tars.1
IMAGE=harbor.tarsai.tw:18080/<客戶>/tars-litellm:$VERSION
docker build -f deploy/tars/Dockerfile --build-arg TARS_LITELLM_VERSION=$VERSION -t $IMAGE deploy/tars
docker push $IMAGE
```

- 建置時會跑 `check.py`：hook 依賴的 LiteLLM 介面（`CustomLogger.async_pre_call_hook` 的參數、
  hook 判斷路徑用的 call type、`proxy_server.llm_router`、router 的部署查詢）有任何一項不見，或四條路徑
  （chat、responses、anthropic messages、generateContent）的思考強度改寫結果不對，建置就失敗。
  LiteLLM 改名通常不會報錯，只會讓 hook 默默不改寫，所以靠這一步擋。
- 建置時也跑 `rebrand.py`：Admin UI 是官方映像裡編譯好的檔案，它在建置時把其中給人看的 LiteLLM 改成
  TARS-LLM（頁面標題、登入頁、說明文字），logo 與 favicon 則由 Dockerfile 的 `UI_LOGO_PATH`、
  `LITELLM_FAVICON_URL` 指到 `assets/`。資料表名稱、程式識別字，以及 UI 拿來和後端回傳值比對的三個名稱
  （`LiteLLM Content Filter`、`LiteLLM Tool Permission Guardrail`、`LiteLLM Gateway`）不改；後端回傳的
  文字（錯誤訊息、`/docs` 的 API 標題）也還是 LiteLLM。升級後一個都沒改到、或頁面標題還是 LiteLLM 的，建置就失敗。
- `.dockerignore` 排除 `.env`：金鑰只放部署機的 `.env`，不進映像。
- 改了 `hooks/` 或 `config.yaml` 都要重新建置、換版號；部署機只拉映像，不需要這個 repo。

### 測試

只需要 Python 與 pytest（不需要 LiteLLM）：

```bash
cd deploy/tars && python -m pytest
```

`pytest.ini` 讓 pytest 不去讀 LiteLLM repo 根目錄的設定。

### 本機開發（conda，不用 Docker 跑閘道）

裝和 `Dockerfile` 同一版的 LiteLLM（PyPI 套件附編譯好的 Admin UI），**不要直接跑這個 fork 的原始碼**：
它的版本較新，會用較新的 migration 改掉資料庫結構，而且沒有編譯好的 Admin UI。

1. 建環境（Python 版本與映像相同），第一次要先產生 Prisma client：

   ```bash
   conda create -n tars-litellm python=3.13 -y && conda activate tars-litellm
   pip install 'litellm[proxy,extra-proxy]==1.110.4' 'prisma==0.11.0'
   prisma generate --schema "$(python -c "import litellm,os;print(os.path.join(os.path.dirname(litellm.__file__),'proxy','schema.prisma'))")"
   ```

2. 在本目錄放 `.env`（已被 `.gitignore` 排除）：`LITELLM_MASTER_KEY`、`LITELLM_SALT_KEY`、`DATABASE_URL`，再加
   `STORE_MODEL_IN_DB=True`、`PYTHONPATH=hooks`。資料庫需要本機連得到的 PostgreSQL；沿用既有資料時，
   `LITELLM_SALT_KEY` 必須和建立那些資料時用的完全相同。

3. 在本目錄啟動（`dev.sh` 先跑 `rebrand.py` 讓 Admin UI 顯示 TARS-LLM、設好 logo，再起 LiteLLM）：

   ```bash
   conda activate tars-litellm && ./dev.sh
   ```

4. 確認 `curl http://127.0.0.1:4000/health/readiness` 回 200；`PYTHONPATH=hooks python check.py` 用本機的 LiteLLM
   跑建置時那個檢查。

本機的 LiteLLM 是 PyPI 套件，Admin UI 是官方原版，所以 `dev.sh` 每次啟動前都跑 `rebrand.py` 改已安裝套件裡的 UI
（改過的不會再動，重裝 LiteLLM 後也會自動補上），logo 與 favicon 指到 `assets/`。`rebrand.py` 失敗時只警告、照樣啟動；
映像則在建置時就改好，不需要這一步。

改 `hooks/*.py` 後重啟即生效，不必重建映像；部署前仍要照「建置映像」建一次，讓 `check.py` 在映像裡跑過。

## 部署

1. 建 LiteLLM 自己的 PostgreSQL 資料庫（只做一次）：照 [DATABASE.md](DATABASE.md) 的「A. 新建資料庫」做。
   可以和呼叫端（例如 pwc_tars）放同一台 PostgreSQL 伺服器，但要是自己的資料庫與帳號。
   要把既有的 LiteLLM 資料庫搬到另一台，見同一份文件的「B. 把既有資料搬過來」。

2. 部署機放 `docker-compose.yml`，`cp .env.example .env` 後填入：
   - `TARS_LITELLM_IMAGE`：建好、推到 Harbor 的映像（固定版號）
   - `LITELLM_MASTER_KEY`、`LITELLM_SALT_KEY`：各自 `openssl rand -hex 32` 後前面加 `sk-`。
     **`LITELLM_SALT_KEY` 一旦設定就不能改**，否則存在資料庫裡的供應商金鑰全部解不開
   - `DATABASE_URL`
   - Admin UI 登入：`UI_USERNAME`、`UI_PASSWORD`；要改用呼叫端的帳號登入，見「用呼叫端的帳號登入 Admin UI」。

3. 啟動：`docker compose up -d`，確認 `curl http://<host>:4000/health/readiness` 回 200。

4. 發 virtual key：每個呼叫端（或每個客戶）各發一把，用量與限額就能分開算：

   ```bash
   curl -s http://<host>:4000/key/generate \
     -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H 'Content-Type: application/json' \
     -d '{"key_alias": "<呼叫端名稱>"}'
   ```

5. 在 Admin UI 加 Credentials 與模型（見「新增或修改模型」）。

正式環境：至少兩個實例放在負載平衡後面、共用同一個資料庫；多實例時每把 key 的限速與模型冷卻狀態要接
Redis 才能共用（LiteLLM 的 `router_settings` Redis 設定）。

**和其他服務放在同一台 docker 主機**（例如 pwc_tars）、要走 docker 內部網路時，另外放一個
`docker-compose.override.yml` 加入對方的網路，不要改 `docker-compose.yml`：

```yaml
services:
  litellm:
    networks: [app-network]
networks:
  app-network:
    external: true
```

## 升級 LiteLLM

1. 改 `Dockerfile` 的 `LITELLM_BASE_IMAGE`（新版官方映像，含 digest），版號改成 `<新版本>-tars.1`，照「建置映像」建置。
   `check.py` 不過就是 hook 要跟著改。
2. 在測試環境換上新映像（改 `.env` 的 `TARS_LITELLM_IMAGE` 後 `docker compose up -d`），跑一次思考強度的端對端檢查、
   用一位 `tpd_limit` 很小的 customer 確認每日 token 上限會擋（升級後 LiteLLM 若自己開始檢查 `tpd_limit`，
   就該拿掉這個 hook），
   並確認呼叫端讀 `GET /model/info` 正常（`litellm_params` 不含金鑰、`model_info` 含自訂欄位）；
   `check.py` 驗不到這部分。
3. 推到 Harbor，正式環境同樣改 `.env` 的 `TARS_LITELLM_IMAGE` 後 `docker compose up -d`；有問題就把版號改回上一版。

需要改 LiteLLM 原始碼（hook、callback、自訂 provider 等擴充點做不到的）時，先試著在 `Dockerfile` 對官方映像
套補丁並記下原因，能回饋 upstream 的就提 PR；改動大到補丁維護不了，才改成從這個 fork 的原始碼建置。
`enterprise/` 目錄與部分功能是 LiteLLM 的商業授權，改動或對外提供前先確認授權條款。
