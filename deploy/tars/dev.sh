#!/usr/bin/env bash
# 本機開發（conda，不用 Docker）啟動閘道：先讓 Admin UI 顯示 TARS-LLM，再起 LiteLLM。
#
#   conda activate tars-litellm && ./dev.sh            # 其他參數接在後面，原樣傳給 litellm
#
# 映像在建置時就跑過 rebrand.py，不需要這支。本機的 LiteLLM 是 PyPI 套件，Admin UI 是官方原版，
# rebrand.py 改的是已安裝套件裡的檔案，所以每次啟動前都跑一次：已經改過的什麼都不動，重裝
# LiteLLM 後也不會忘記。它在本機失敗只警告、照樣啟動；建置映像時則會擋下來。
#
# 讀本目錄的 .env（LITELLM_MASTER_KEY、LITELLM_SALT_KEY、DATABASE_URL、STORE_MODEL_IN_DB、
# PYTHONPATH=hooks…）。LITELLM_PORT（預設 4000）、LITELLM_NUM_WORKERS（預設 1）可從外面覆蓋。

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

[[ -f .env ]] || { echo "找不到 $(pwd)/.env（見 README「本機開發」第 2 步）" >&2; exit 1; }
set -a
# shellcheck disable=SC1091
source .env
set +a

# 與 Dockerfile 的 UI_LOGO_PATH / LITELLM_FAVICON_URL 相同，指到本目錄的 assets/
export UI_LOGO_PATH="${UI_LOGO_PATH:-${PWD}/assets/logo.png}"
export LITELLM_FAVICON_URL="${LITELLM_FAVICON_URL:-${PWD}/assets/favicon.ico}"

python rebrand.py || echo "⚠ rebrand.py 失敗，Admin UI 會顯示 LiteLLM（多半是 LiteLLM 升級後 UI 結構變了，建置映像時也會失敗）" >&2

# LiteLLM 讀到 database_url: os.environ/… 時會把「工作目錄的上兩層」放到 sys.path 最前面。從本目錄啟動，
# 上兩層就是這個 fork 的原始碼，多 worker 時每個 worker 會改載入它（沒有編譯過的 rust 模組）而起不來。
# 所以改從 hooks/ 啟動（上兩層是 deploy/，沒有 litellm 套件），設定檔與 PYTHONPATH 用絕對路徑。
here="${PWD}"
export PYTHONPATH="${here}/hooks"
cd hooks
exec litellm --config "${here}/config.yaml" --port "${LITELLM_PORT:-4000}" --num_workers "${LITELLM_NUM_WORKERS:-1}" "$@"
