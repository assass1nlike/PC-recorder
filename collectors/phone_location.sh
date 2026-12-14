#!/data/data/com.termux/files/usr/bin/sh
# 手机位置记录，在手机的 Termux 里跑。每 5 分钟记一次定位，追加到 Termux 私有目录的 location.jsonl，
# 电脑上的 phone 采集器每次同步用 adb run-as 把新记录拉走，写进 data/location/。
# 写在私有目录而不是共享存储，是因为共享存储要额外的存储权限，系统升级或重装 Termux 后经常失效。
#
# 准备（一次性）：
#   pkg install termux-api          # 还要装 Termux:API 这个独立的 app
#   给 Termux:API 授予定位权限，选「始终允许」（后台跑，只给「使用期间」不够）
#   termux-wake-lock                # 免得后台被杀（系统里也要把 Termux 的电池优化关掉）
#
# 运行：phone-location &          （直接跑家目录那份时用 sh ~/phone_location.sh &）
#
# 两个和系统限制有关的事实，决定了脚本为什么这么写：
#   1. 主动取新定位（不带 -r last）在后台会被系统丢掉，一分多钟后返回空。Android 14 起后台持续取
#      定位要求带 location 类型的前台服务，Termux:API 没有，只有 Termux 在屏幕上时请求才算数。
#   2. -r last 读的是系统缓存里「最后一次已知定位」，由手机上任何应用（地图、天气等）的定位请求
#      刷新，自己不会动。所以常态是骑在缓存上：缓存变了就记一条，没变就不重复记。
# 手机不跑任何定位应用、用户也不看 Termux 的时候，这里几乎没有新点。这是系统限制，不用 root 绕不过。

# 用绝对路径，不依赖 $HOME：家目录在不同启动方式下可能不一致，写错地方电脑端就拉不到。
FILE=/data/data/com.termux/files/home/location.jsonl

# termux-api 靠 $PREFIX/tmp 下的文件和应用通信。从 Termux 会话里启动时这些变量本来就有，
# 从 adb 后台拉起时没有，命令会一声不响地返回空，所以这里补上默认值。
PREFIX=${PREFIX:-/data/data/com.termux/files/usr}
TMPDIR=${TMPDIR:-$PREFIX/tmp}
PATH=$PREFIX/bin:$PATH
export PREFIX TMPDIR PATH

# elapsedMs 是这次定位距今多少毫秒，不是定位发生的时刻；减掉它才是真实的定位时刻，
# 否则原地不动时会把同一处旧定位按时钟时间重复记成很多个新点。
# 相邻两次记录至少要差 1 分钟，同一个定位就不会被反复写。
lastt=0
n=0
while true; do
  n=$((n + 1))
  j=''
  # 每 6 轮（约半小时）试一次主动取新定位。Termux 正好在前台时要得到，否则超时返回空。
  if [ $((n % 6)) -eq 1 ]; then
    j=$(timeout 90 termux-location -p network 2>/dev/null | tr -d '\n\r')
  fi
  case $j in
    '{'*) ;;
    *) j=$(termux-location -p network -r last 2>/dev/null | tr -d '\n\r') ;;
  esac
  case $j in
    '{'*) ;;
    *) j=$(termux-location -p gps -r last 2>/dev/null | tr -d '\n\r') ;;
  esac
  case $j in
    '{'*)
      em=$(printf '%s' "$j" | sed -n 's/.*"elapsedMs": *\([0-9][0-9]*\).*/\1/p')
      if [ -n "$em" ]; then
        t=$(( $(date +%s%3N) - em ))
        if [ $(( t - lastt )) -ge 60000 ]; then
          printf '{"t":%s,%s\n' "$t" "${j#\{}" >> "$FILE"
          lastt=$t
        fi
      else
        printf '%s 定位结果里没有 elapsedMs：%s\n' "$(date '+%m-%d %H:%M:%S')" "$j" >> "$FILE.log"
      fi
      ;;
    *)
      printf '%s termux-location 没有输出：%s\n' "$(date '+%m-%d %H:%M:%S')" "$j" >> "$FILE.log" ;;
  esac
  sleep 300
done
