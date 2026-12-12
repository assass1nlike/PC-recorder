#!/data/data/com.termux/files/usr/bin/sh
# 手机位置记录，在手机的 Termux 里运行。每 5 分钟把一次定位追加到共享存储，
# 电脑上的 phone 采集器每次同步（15 分钟一次）会把新行拉走，写进 data/location/。
#
# 准备（一次性）：
#   pkg install termux-api          # 还要装 Termux:API 这个独立的 app，并给它定位权限
#   termux-setup-storage            # 允许 Termux 读写共享存储
#   termux-wake-lock                # 免得后台被杀（系统里也要把 Termux 的电池优化关掉）
# 运行：
#   sh ~/phone_location.sh &

DIR=/sdcard/Download/pc-recorder
mkdir -p "$DIR"

while true; do
  termux-location -p network -r last 2>/dev/null >> "$DIR/location.jsonl"
  sleep 300
done
