#!/data/data/com.termux/files/usr/bin/sh
# 手机位置记录，在手机的 Termux 里运行。每 5 分钟把一次定位追加到共享存储，
# 电脑上的 phone 采集器每次同步（15 分钟一次）会把新记录拉走，写进 data/location/。
#
# 准备（一次性）：
#   pkg install termux-api          # 还要装 Termux:API 这个独立的 app，并给它定位权限
#   termux-setup-storage            # 允许 Termux 读写共享存储
#   termux-wake-lock                # 免得后台被杀（系统里也要把 Termux 的电池优化关掉）
# 运行：
#   sh ~/phone_location.sh &

DIR=/sdcard/Download/pc-recorder
mkdir -p "$DIR"

# termux-location 输出多行缩进的 JSON，压成一行再追加，文件才是逐条可读的 jsonl。
# 它本身不给时间（只有 elapsedMs），所以这里补一个毫秒时间戳，否则电脑端没法按时间归档。
while true; do
  j=$(termux-location -p network 2>/dev/null | tr -d '\n\r')
  case $j in
    '{'*)
      printf '{"t":%s,%s\n' "$(date +%s%3N)" "${j#\{}" >> "$DIR/location.jsonl" ;;
  esac
  sleep 300
done
