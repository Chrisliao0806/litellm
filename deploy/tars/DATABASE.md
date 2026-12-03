# 閘道的資料庫

LiteLLM 需要一個 PostgreSQL 資料庫。可以放在和呼叫端（例如 pwc_tars）**同一台 PostgreSQL 伺服器**，
但一定要是**自己的資料庫與帳號**。照下面的步驟由上往下做即可。

- [開始之前](#開始之前)
- [A. 新建資料庫](#a-新建資料庫)：第一次部署。
- [B. 把既有資料搬過來](#b-把既有資料搬過來)：已經有一個在跑的 LiteLLM，要換資料庫。
- [C. 驗證](#c-驗證)
- [D. 還原](#d-還原)
- [注意事項](#注意事項)

每一步都有「指令」和「範例」。指令裡 `<...>` 的地方換成自己的值；範例是填好值之後的樣子與預期輸出。

> 這份文件的指令在 2026-12-04 逐條執行過（PostgreSQL 15、LiteLLM 1.110.4）。唯一沒有實際執行的是
> `docker compose up -d` / `docker compose stop litellm`，只確認過 `docker-compose.yml` 裡的服務名稱是 `litellm`。

---

## 開始之前

**需要的工具**：`psql`、`pg_dump`、`openssl`、`curl`。

```bash
psql --version && pg_dump --version && openssl version && curl --version | head -1
```

範例輸出：

```text
psql (PostgreSQL) 15.20 (Debian 15.20-1.pgdg13+1)
pg_dump (PostgreSQL) 15.20 (Debian 15.20-1.pgdg13+1)
OpenSSL 3.5.7 9 Jun 2026 (Library: OpenSSL 3.5.7 9 Jun 2026)
curl 8.7.1 (x86_64-apple-darwin26.0) libcurl/8.7.1 (SecureTransport) LibreSSL/3.3.6 zlib/1.2.12 nghttp2/1.69.0
```

- 機器上沒有 `psql` / `pg_dump` 時，進一個官方 PostgreSQL 容器裡操作即可：`docker run --rm -it postgres:<版本> bash`。
  那個容器裡有 `psql`、`pg_dump`、`openssl`，**沒有 `curl`**：A、B、D 與 C4、C5 在容器裡做，C1 到 C3 的 `curl` 在主機上做。
- 搬遷（B）時 `pg_dump` 的版本**不能比來源資料庫舊**，否則會拒絕執行。
- 所有指令請在**同一個終端機**依序執行，後面的步驟會用到前面 `export` 的變數。

---

## A. 新建資料庫

### A1. 設定變數

```bash
export PG_HOST=<PostgreSQL 主機>
export PG_PORT=5432
export PG_ADMIN=<有建庫權限的帳號>
export LITELLM_DB_PASSWORD="$(openssl rand -base64 32 | tr -d '/+=')"
```

範例：

```bash
export PG_HOST=10.0.0.12
export PG_PORT=5432
export PG_ADMIN=postgres
export LITELLM_DB_PASSWORD="$(openssl rand -base64 32 | tr -d '/+=')"
```

最後一行會產生一組約 42 個字的隨機密碼（只有英數字，可以直接放進連線字串），不會顯示在畫面上。

### A2. 建立帳號與資料庫

```bash
psql "host=$PG_HOST port=$PG_PORT user=$PG_ADMIN dbname=postgres" \
  -v ON_ERROR_STOP=1 -v pw="$LITELLM_DB_PASSWORD" <<'SQL'
CREATE ROLE litellm LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';
CREATE DATABASE litellm OWNER litellm;
REVOKE CONNECT ON DATABASE litellm FROM PUBLIC;
SQL
```

`psql` 會詢問 `$PG_ADMIN` 的密碼。不想被詢問，先執行 `export PGPASSWORD=<管理帳號的密碼>`，做完後 `unset PGPASSWORD`。

範例輸出：

```text
CREATE ROLE
CREATE DATABASE
REVOKE
```

出現 `role "litellm" already exists` 代表之前建過，不要重跑；確認既有的帳號與資料庫是否就是要用的那一組。

### A3. 產生連線字串，寫進 `.env`

```bash
export NEW_DATABASE_URL="postgresql://litellm:${LITELLM_DB_PASSWORD}@${PG_HOST}:${PG_PORT}/litellm"
echo "DATABASE_URL=${NEW_DATABASE_URL}"
```

範例輸出：

```text
DATABASE_URL=postgresql://litellm:Xk3vQ9mT...（42 個字）@10.0.0.12:5432/litellm
```

把這一行貼進部署機的 `.env`，取代原本的 `DATABASE_URL`。**密碼只存在這個檔案，請備份。**

確認新帳號登得進去，而且沒有管理權限：

```bash
psql "$NEW_DATABASE_URL" -Atc "select current_user, current_database(), (select rolsuper or rolcreatedb or rolcreaterole from pg_roles where rolname = current_user)"
```

範例輸出（最後一欄 `f` 代表沒有任何管理權限）：

```text
litellm|litellm|f
```

### A4. 啟動閘道

要搬既有資料的話，**先不要啟動**，跳到 B。全新部署才執行：

```bash
docker compose up -d
```

全新的資料庫不用另外建表，LiteLLM 啟動時會自己建。接著做 [C. 驗證](#c-驗證)。

---

## B. 把既有資料搬過來

先做完 A1 到 A3（不要做 A4）。

### B1. 停掉閘道

```bash
docker compose stop litellm
```

搬的過程中不能有寫入，否則新舊資料會不一致。不是用 docker compose 跑的（例如開發機直接執行 `litellm`），就用原本的方式把程序停掉。

### B2. 搬資料

```bash
export OLD_DATABASE_URL=<原本的 DATABASE_URL>
pg_dump --no-owner --no-privileges "$OLD_DATABASE_URL" | psql -v ON_ERROR_STOP=1 -q "$NEW_DATABASE_URL"
```

範例：

```bash
export OLD_DATABASE_URL=postgresql://litellm:oldpassword@10.0.0.30:5432/litellm
pg_dump --no-owner --no-privileges "$OLD_DATABASE_URL" | psql -v ON_ERROR_STOP=1 -q "$NEW_DATABASE_URL"
```

範例輸出（只會有幾行 `set_config` / `setval`，沒有 `ERROR` 就是成功）：

```text
 set_config
------------

(1 row)

 setval
--------
      1
(1 row)
```

18 MB 的資料庫約幾秒鐘。出現 `ERROR` 時指令會中止；修正原因後，先照 [D](#d-還原) 最後一段把新資料庫刪掉重建，再重跑，不要在搬到一半的資料庫上繼續。

### B3. 比對每張表的筆數

```bash
count_rows() {
  psql "$1" -At -c "select format('select %L, count(*) from %I;', tablename, tablename) from pg_tables where schemaname = 'public' order by 1" \
    | psql "$1" -At -f -
}
diff <(count_rows "$OLD_DATABASE_URL") <(count_rows "$NEW_DATABASE_URL") && echo "筆數一致"
```

範例輸出：

```text
筆數一致
```

不一致時會列出有差異的表，例如：

```text
25c25
< LiteLLM_DailyEndUserSpend|60
---
> LiteLLM_DailyEndUserSpend|61
```

要看到「筆數一致」才繼續。**這一步要在啟動閘道之前做**：啟動後新資料庫會開始有新的寫入，再比就一定不一致。

### B4. 啟動閘道

確認 `.env`：`DATABASE_URL` 是 A3 產生的那一行；**`LITELLM_SALT_KEY` 和 `LITELLM_MASTER_KEY` 維持原值，不能改**。

```bash
docker compose up -d
```

---

## C. 驗證

```bash
export GATEWAY=http://<閘道主機>:4000
export VIRTUAL_KEY=<呼叫端用的 virtual key>
```

範例：

```bash
export GATEWAY=http://10.0.0.20:4000
export VIRTUAL_KEY=sk-xxxxxxxxxxxxxxxxxxxxxx
```

### C1. 閘道連上資料庫了

```bash
curl -s "$GATEWAY/health/readiness"
```

範例輸出：

```text
{"status":"healthy","db":"connected"}
```

`"db":"Not connected"` 或連不上，先看閘道的 log（`docker compose logs litellm`），通常是 `DATABASE_URL` 寫錯或閘道主機連不到資料庫。

### C2. 模型都在

```bash
curl -s "$GATEWAY/model/info" -H "Authorization: Bearer $VIRTUAL_KEY" | grep -o '"model_name"' | wc -l
```

範例輸出：

```text
26
```

應該和搬遷前的模型數相同。全新部署是 `0`，等在 Admin UI 加完模型才會有。

### C3. 供應商金鑰解得開（只有搬遷需要）

挑一個便宜的模型實際呼叫一次：

```bash
curl -s "$GATEWAY/v1/chat/completions" -H "Authorization: Bearer $VIRTUAL_KEY" -H 'Content-Type: application/json' \
  -d '{"model": "<模型名稱>", "messages": [{"role": "user", "content": "Say OK"}]}'
```

範例：

```bash
curl -s "$GATEWAY/v1/chat/completions" -H "Authorization: Bearer $VIRTUAL_KEY" -H 'Content-Type: application/json' \
  -d '{"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": "Say OK"}]}'
```

範例輸出（節錄，重點是 `"content":"OK"` 與 `"finish_reason":"stop"`）：

```text
{"id":"...","model":"gemini-3.8-flash","object":"chat.completion","choices":[{"finish_reason":"stop","index":0,"message":{"role":"assistant","content":"OK", ...}}],"usage":{"total_tokens":53, ...}}
```

回覆是供應商的金鑰錯誤（`AuthenticationError`），代表 `LITELLM_SALT_KEY` 和原本的不一樣，存著的金鑰解不開。

### C4. 用量有寫進新資料庫

C3 呼叫完，等一分鐘（LiteLLM 分批寫入），然後：

```bash
psql "$NEW_DATABASE_URL" -Atc 'select count(*), max("startTime") from "LiteLLM_SpendLogs"'
```

範例輸出（筆數｜最新一筆的時間，UTC）：

```text
393|2026-12-04 02:17:45.032
```

最新一筆的時間應該是剛才呼叫的時間。

### C5. 這個帳號碰不到別人的資料

和別的系統共用同一台時，挑那台上另一個資料庫的任一張表試：

```bash
psql "postgresql://litellm:${LITELLM_DB_PASSWORD}@${PG_HOST}:${PG_PORT}/<另一個資料庫>" -c 'select 1 from <任一張表> limit 1'
```

範例：

```bash
psql "postgresql://litellm:${LITELLM_DB_PASSWORD}@${PG_HOST}:${PG_PORT}/tarsdb" -c 'select 1 from sys_config limit 1'
```

範例輸出（**出現這個錯誤才是對的**）：

```text
ERROR:  permission denied for table sys_config
```

如果查得到資料，代表那張表對所有帳號開放了讀取，要請那個資料庫的管理者收回。

---

## D. 還原

搬遷後有問題，要退回原本的資料庫：

```bash
docker compose stop litellm
```

把 `.env` 的 `DATABASE_URL` 改回原本的值（B2 的 `$OLD_DATABASE_URL`），然後：

```bash
docker compose up -d
```

切換之後才寫進新資料庫的用量紀錄不會回到舊資料庫。

確定不用新資料庫了才刪除（**無法復原**；閘道要先停掉，否則還有連線時刪不掉）：

```bash
psql "host=$PG_HOST port=$PG_PORT user=$PG_ADMIN dbname=postgres" -v ON_ERROR_STOP=1 <<'SQL'
DROP DATABASE litellm;
DROP ROLE litellm;
SQL
```

範例輸出：

```text
DROP DATABASE
DROP ROLE
```

---

## 注意事項

| 項目 | 說明 |
|---|---|
| 不要共用資料庫 | 可以同一台伺服器，不可以同一個資料庫。LiteLLM 啟動與升級時會自己建表、改表，它不認得別人的表 |
| `LITELLM_SALT_KEY` | 資料庫裡的供應商金鑰用它加密。換了就全部解不開，只能重新輸入金鑰 |
| 連線數 | 每個 LiteLLM worker 各開一組連線。加上同一台上其他系統的連線，不要超過伺服器的上限：`psql "$NEW_DATABASE_URL" -Atc 'show max_connections'`（範例輸出 `200`） |
| 用量紀錄 | 每個模型呼叫寫一筆到 `LiteLLM_SpendLogs`，成長比一般業務資料快，請設定保留期限 |
| 其他資料庫 | `litellm` 帳號連得上同一台的其他資料庫（PostgreSQL 預設），但讀不到裡面的表（C5）。要連都連不上，需在那些資料庫上 `REVOKE CONNECT ... FROM PUBLIC` |
| 呼叫端 | 不要直接查 LiteLLM 的表，升版時結構會變；用它的 API |
| 多個閘道實例 | 用同一組 `DATABASE_URL`、`LITELLM_SALT_KEY`、`LITELLM_MASTER_KEY` 啟動，就是同一套設定 |
