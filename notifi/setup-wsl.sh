#!/usr/bin/env bash
# NOTIFI — M0 / T01–T03: chuẩn bị WSL2 (Ubuntu) cho backend.
# Chạy TRONG WSL2 (Ubuntu), KHÔNG chạy trên Windows:
#   cd /mnt/d/Android/android_studio_project/notifi && bash setup-wsl.sh
# Idempotent: chạy lại an toàn.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$REPO_DIR/server/.venv"

echo "==> [T01] Kiểm tra Python 3.11+"
if ! command -v python3 >/dev/null; then
  echo "Chưa có python3. Chạy: sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
  exit 1
fi
PY_OK=$(python3 -c 'import sys; print(1 if sys.version_info >= (3,11) else 0)')
if [ "$PY_OK" != "1" ]; then
  echo "python3 là $(python3 --version) — cần 3.11+."
  echo "Ubuntu 24.04 (noble) có sẵn 3.12. Ubuntu 22.04: sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt install python3.12 python3.12-venv"
  exit 1
fi
python3 --version
if ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
  echo "    Cài python3-venv để tạo virtualenv..."
  sudo DEBIAN_FRONTEND=noninteractive apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv
fi
echo "    OK"

echo "==> [T02] Redis: cài (nếu chưa) và bind nội bộ"
if ! command -v redis-server >/dev/null; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y redis-server
fi
if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet redis-server 2>/dev/null; then
  sudo systemctl disable --now redis-server
fi
CONF=/etc/redis/redis-notifi.conf
# Không sửa /etc/redis/redis.conf gốc: tạo file cấu hình riêng, dễ soi và khôi phục.
sudo tee "$CONF" >/dev/null <<'EOF'
# NOTIFI — Redis cho M0: CHỈ lắng nghe trong WSL2, không mở ra LAN/Windows.
bind 127.0.0.1 ::1
protected-mode yes
port 6379
# Không có mật khẩu vì chỉ bind loopback. Không đổi bind sang 0.0.0.0.
save 900 1
appendonly no
EOF
sudo mkdir -p /var/log/redis
# Khởi động redis với cấu hình trên (nếu đang chạy bản khác thì dừng trước)
redis-cli -h 127.0.0.1 ping >/dev/null 2>&1 && redis-cli -h 127.0.0.1 shutdown nosave || true
sudo redis-server "$CONF" --daemonize yes --logfile /var/log/redis/redis-notifi.log
sleep 0.5
if [ "$(redis-cli -h 127.0.0.1 ping 2>/dev/null)" = "PONG" ]; then
  echo "    redis-cli ping → PONG"
else
  echo "    Redis không phản hồi. Xem /var/log/redis/redis-notifi.log"; exit 1
fi
# Kiểm tra KHÔNG mở ra ngoài: địa chỉ IP không phải loopback phải bị từ chối
WSL_IP=$(hostname -I | awk '{print $1}')
if redis-cli -h "$WSL_IP" ping >/dev/null 2>&1; then
  echo "    !! Redis đang lắng nghe trên $WSL_IP — SAI. Kiểm tra lại cấu hình."; exit 1
fi
echo "    Redis chỉ bind loopback: OK"

echo "==> [T03] venv + RQ"
[ -d "$VENV_DIR" ] || python3 -m venv "$VENV_DIR"
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"
pip install --upgrade pip >/dev/null
pip install -r "$REPO_DIR/server/requirements.txt"
python - <<'PY'
import fastapi, uvicorn, redis, rq
print(f"    fastapi {fastapi.__version__} · uvicorn {uvicorn.__version__} · redis-py {redis.__version__} · rq {rq.__version__}")
# --with-scheduler yêu cầu rq>=1.2; rq-scheduler riêng KHÔNG cần.
from rq.cli import main  # noqa: F401
PY
rq worker notifi --with-scheduler --burst -u redis://127.0.0.1:6379/0 >/dev/null
echo "    rq worker notifi --with-scheduler --burst OK"
( cd "$REPO_DIR/server" && python -c "import app.main; print('    app.main import OK')" )

cat <<EOF

==> Xong T01–T03. Khởi động backend tạm (T06/T07):
    source $VENV_DIR/bin/activate
    cd $REPO_DIR/server && uvicorn app.main:app --host 0.0.0.0 --port 8000

Redis đang chạy nền với $CONF (mỗi lần mở lại WSL cần chạy lại
\`sudo redis-server $CONF --daemonize yes\`, xem docs/env-notes.md).
EOF
