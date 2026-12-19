# PC-recorder：Windows 电脑使用记录

在 Windows 上后台记录电脑的使用数据，按天写入 `data/`，可选定时上传到私有的 Hugging Face dataset；每天自动用 LLM 推断各时段在做什么，并提供按天查看的本地仪表盘。

## 使用

- 环境：Python 3.13，在项目根目录建 `.venv` 并安装 `requirements.txt`：
  ```powershell
  python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
  ```
- 配置：把 `config.example.toml` 复制为 `config.toml` 按需修改（上传仓库、代理、Firefox profile、WSL 发行版、微信解密模块、LLM 接口）。所有字段都可省略，不配置时不上传、不采集微信、不做时段标注。`config.toml` 不进 git。
- 启动：运行 `start.vbs`，后台无窗口运行。配置了上传仓库时，启动后立即上传一次，之后每 30 分钟一次；休眠恢复约 20 秒后补传，失败 5 分钟后重试，每批最多约 300 MB。临时不想上传时用 `.venv\Scripts\python run.py --no-upload` 手动启动。
- 停止：`powershell -File stop.ps1`；查看是否在运行：`powershell -File check.ps1`。
- 开机自启：运行 `install_autostart.ps1`，在启动文件夹创建 `PC-recorder.lnk`，登录后自动运行 `start.vbs`。
- 某个采集器依赖的配置或外部模块缺失时只跳过该采集器，并记到 `data/errors/`。

## 手机

手机上没有常驻采集程序；数据由电脑端通过 adb 无线调试拉取，需要时手动跑 `phonesync`。下面是一次性设置。

**adb。** 电脑上装 Android platform-tools，在 `config.toml` 的 `[phone] adb` 写 `adb.exe` 路径，或直接放进 PATH。

**三个 Termux 包必须同签名。** Termux、Termux:API、Termux:Boot 共用 `sharedUserId=com.termux`，签名不同会被系统拒绝安装，报 `Apps that share the same user requires the same signature`。三者统一装 GitHub 的 debug 构建：Termux 和 Termux:API 在 [termux-app releases](https://github.com/termux/termux-app/releases)，Termux:Boot 在 [termux-boot releases](https://github.com/termux/termux-boot/releases)（文件名形如 `termux-boot-app_v0.8.1+github.debug.apk`）。Play 商店的 Termux 已停止维护，F-Droid 的构建签名与 GitHub debug 构建不同，不能混装。装完用 `adb shell dumpsys package com.termux | grep signatures` 核对，三个包应是同一个摘要。

**权限。** 系统设置里给 Termux:API 授予短信、通话记录、定位，定位选「始终允许」（只给「使用期间」读不到后台定位）。然后在 Termux 里 `pkg install termux-api`，执行一次 `termux-wake-lock`，并把 Termux 加进电池优化白名单、关掉后台限制。

**无线调试。** 开发者选项 → 无线调试 → 使用配对码配对设备，记下端口和 6 位码，在电脑上：

```powershell
adb pair <IP>:<配对端口> <配对码>
```

配对码和端口每次重开无线调试都会变。手机连在电脑热点上时 IP 在 `192.168.137.x`，`phone.py` 会从 ARP 表和端口扫描里自己找。

**定位。** 手机装 GPSLogger（`com.mendhak.gpslogger`），分钟级。装上后授予定位、后台定位、通知权限，打开点 `START LOGGING` 即可，默认就是每分钟一个点、GPX 格式，写到 `/sdcard/Android/data/com.mendhak.gpslogger/files/YYYYMMDD.gpx`，电脑端每次同步拉最近 10 天的文件。它靠前台服务常驻，通知栏会一直挂一条。

记录只在应用进程活着时进行，所以要保证它不被清掉。侧栏进 General Options，把 `Start on bootup` 和 `Start on app launch` 都打开；系统的应用启动管理里改成手动管理，自启动、关联启动、后台活动三项全开；最近任务里给它加锁。也可以用 adb 直接加白名单：

```powershell
adb -s <IP>:<端口> shell cmd deviceidle whitelist +com.mendhak.gpslogger
adb -s <IP>:<端口> shell cmd appops set com.mendhak.gpslogger RUN_IN_BACKGROUND allow
```
**Termux 的用途。** 短信、通话、联系人三项靠 `termux-sms-list`、`termux-call-log`、`termux-contact-list` 读，这些二进制在 Termux 自己的根文件系统里，由 adb 以它的身份执行。所以 Termux 要装（GitHub 的 debug 版 APK，否则 `run-as` 进不去），但不需要它常驻运行，也不需要开机自启。

## 记录内容

数据全部是 `data/<类别>/YYYY-MM-DD.jsonl`，每行带本地时区时间戳。

- `apps`：每 5 秒一条，按应用名聚合，状态取该应用所有进程中最高的一个。
  - `tray`：没有可见窗口
  - `offscreen`：窗口最小化、在其它虚拟桌面或在所有显示器之外
  - `onscreen`：窗口在屏幕上，但被上层窗口完全遮挡
  - `visible`：窗口在屏幕上且至少有一部分未被遮挡
  - 遮挡用上层窗口矩形近似，半透明悬浮窗会被当作遮挡物。
- `keys`：每次按键一条，含修饰键和前台应用，可还原输入文本。
- `mouse`：点击和滚轮逐条记录，移动每秒最多一条。
- `clipboard`：剪贴板变化时记录，文本记全文，图片只记大小和哈希，文件记路径。
- `browser`：Firefox、Chrome、Edge 的历史访问记录，用 `browser` 字段区分来源。Chrome 和 Edge 读 Default profile，带 `duration_us`（浏览器自己统计的停留时长，微秒），时间戳是 1601 年起的微秒（`epoch: chromium`）。
- `firefox_dwell`：在 Firefox 里看每个页面的停留时长。只有 Firefox 在前台、未锁屏、2 分钟内有键鼠操作时才计时；网址通过窗口标题到 Firefox 会话文件里匹配，匹配不到记为 unknown（如无痕窗口）。
- `browser_dwell`：Chrome 和 Edge 在前台时的页面停留，规则同上。网址在页面结束时用窗口标题到浏览器历史库里匹配。
- `shell`：PowerShell 和 WSL 的命令历史。
- `ai_sessions/`：Claude Code 和 Codex 的会话文件，按增量复制。
- `agy_sessions/`：Antigravity 的会话库（明文 SQLite），文件变化时整体复制。
- `pc_state`：电脑状态，分为使用中、离开（5 分钟无键鼠）、锁屏，每 10 秒判断一次，只在变化时记一条；采样间隔异常变长时记一条 gap，用来区分电脑睡眠和采集器停过。
- `power_events`：开机、关机、休眠、唤醒、Modern Standby 进出事件，取自 Windows 系统日志，事件时间为 UTC。
- `recent_files`：Windows 最近打开的文件。
- `chat_wechat`：微信 4.x 里自己发送的消息（私聊和群聊，对方的消息不记录），含会话 id、消息时间、类型和正文。
- `wechat_view`：微信里点开了哪个会话，取自会话库里每个会话"清空未读"的时刻，每分钟检查一次。只能反映点开有未读或新消息的会话，不记对方消息内容。
- `app_detail`：窗口标题之外的应用内信息，用 Windows UI Automation 读前台窗口的界面元素，每 5 秒一次，内容变化才记，规则同页面停留。目前支持：
  - PDF-XChange：文档名和当前页码，换页时附页面开头约 300 字。
  - Claude 桌面端：当前会话名和模式（chat 或 code）。
  - 飞书：当前所在模块（消息、云文档、日历等）。
- `garmin`：Garmin Connect 健康数据，每小时同步一次，每天一个文件，`kind` 字段区分 `stats`（步数、卡路里、心率、压力、睡眠得分、体电量等当日汇总）、`sleep`（睡眠阶段详情）、`hrv`、`body_battery`、`stress`、`spo2`、`respiration`、`heart_rate`（全天心率采样，约每 2 分钟一个点）、`activities`（当天的运动记录）。需先运行 `garmin_login.py` 完成一次性登录。
- `audio`：正在出声的播放器及其窗口标题（曲名），每 10 秒检测，曲目变化时记一条。
- `location`：每 5 分钟一条位置，`src` 区分来源。
  - `pc`：Windows 定位服务给出的经纬度和精度（没有 GPS，靠 WiFi 和 IP 推算，通常几百米），加上当前 WiFi 的 SSID 和 BSSID；取不到坐标时只记 SSID。
  - `phone`：手机的定位，由 `phonesync` 从手机拉取（见下）。`ts` 是定位实际发生的时刻，不是拉取时刻，所以原地不动时一条定位只会记一次。
- `sms`：短信，含收发方向、号码、全文、已读状态和系统里的 `_id`。`calls`：通话记录，含方向、对方（通讯录名与号码）、时长和卡槽。两者都由 `phone` 采集器在每次同步时拉取，首次回填最近 300 条，之后按 `_id` / 指纹去重。手机上没法放常驻脚本，因为短信和通话记录只有 Termux:API 能读，所以采集器用 `adb run-as` 以 Termux 应用的身份执行 `termux-sms-list` / `termux-call-log`；这要求手机装的是可调试的 Termux（见「手机」）。
- `media`：手机相册里新增的照片，记加入时间、路径和所在目录（截图、微信保存、相机等）。系统的 MediaStore 没填照片的 GPS 字段，读 EXIF 要拉原图，所以位置仍只靠 `location` 那条链路。
- `calendar`：手机日历事件，含标题、起止时间、是否全天、地点，按开始时间归日；未来的日程也会出现。
- `phone_state`：每次同步一条手机状态快照，含电量、充电状态、当前连的 WiFi 名和信号强度。
- `contacts`：手机通讯录的变化。每次同步拉全量名单和上次比对，只记新增和删除的联系人（姓名 + 号码），没变就不写。
- `bills`：支付宝和微信支付的账单。手机上没有能直接读的接口，所以用导出的 csv：把账单文件放进项目根目录的 `imports/`，运行 `python collectors/bills.py`，按订单号去重后写进 `data/bills/`，文件移到 `imports/done/`。两种账单的列名不同，按表头关键字找列。
- `phone`：Android 手机的逐条使用事件（应用进入/离开前台、亮熄屏、解锁、通知），通过 adb 无线调试拉取，按事件发生日期分文件。手机需开启无线调试并先 `adb pair` 配对一次；手机上只保留约 10 天的事件，间隔内连上一次即可补齐。同步用 `phonesync`（加 `-Force` 跳过在线判断、强制扫描端口），后台采集器不参与，同一时刻只允许一个同步在跑。
- `screen`：屏幕内容变化时截屏（锁屏、隐私窗口、`[screen] exclude` 中的应用除外），记录全部文字行及位置（`src` 标明来源：`uia` 是从窗口的无障碍树直接读出的原文，`ocr` 是界面不开放无障碍时的截图识别）、新出现的行、上一屏的停留时长和其中有键鼠操作的时长。截图存 `data/screens/日期/小时/`，每小时打包上传，上传满 7 天后本地删除。
- 脱敏：会话文件复制和上传前会把常见格式的密钥（`hf_`、`sk-`、`ghp_` 等）替换成定长的 `前3位 + ***`。源文件里仍是明文。

历史类数据和微信每 10 分钟同步一次。

微信两项依赖一个外部的微信 4.x 数据库解密模块，在 `config.toml` 的 `[wechat] mcp_dir` 指定，接口要求见 `config.example.toml`。不配置则跳过。

## 时段标注

`activity/` 根据已采集的数据推断各时段在做什么。

- `segment.py`：规则切段。按电脑状态切开，使用中的部分以 1 分钟为窗口，取主应用（截屏记录的前台应用停留最久，没有截屏数据时退回按键最多、其次可见时长最长，排除系统进程）和项目目录（前台 AI 工具最近一小时内提问的 cwd），二者相同的相邻窗口合并；短于 2 分钟的并入前一段（切出去又立刻切回来的抖动），2–3 分钟的只在与应用相同的上一段相邻时才并入。当天第一条状态记录之前的状态沿用前一天最后的状态（状态不变时采集器不记新事件）。采集器没运行的区间标为 `nodata`。
- `summarize.py 日期`：把每段压缩成摘要（位置、手表心率与运动、窗口标题、按键数、页面、应用内信息、微信点开与发送、AI 提问）发给 LLM，输出项目、类别、一句话描述和置信度，连同依据写入 `data/activities/日期.jsonl`。离开、锁屏、待机不调模型。接口用 Anthropic Messages API 格式，在 `config.toml` 的 `[llm]` 配置。用 Haiku 级别的模型时一天约几十段，花费很低。注意这会把上述摘要（含窗口标题、AI 提问、微信发送内容）发给模型服务方。
- 自动运行：采集器里的 `daily` 线程每 10 分钟检查一次，对每个已结束的日子检查数据是否齐全，齐全了就标注一次并生成仪表盘数据，休眠或关机错过的日子之后补上，完成的日期记在 `data/_state/daily.json`。要重做某天，从这个文件里删掉该日期即可。齐全的判据：电脑端实时采集过了次日 0:30；`history_sync` 和 `wechat_self` 在日终后跑过一轮同步（state 里的 `synced_at` 不早于次日 0 点）；手机数据在日终后同步过一次（`phonesync`，满 10 天仍未同步则不再等）；Garmin 已同步过当天（`garmin.json` 的 `last_date`）。等待期间仪表盘只显示原始数据。当天的仪表盘数据每小时刷新一次，但不做标注。

## 仪表盘

`dashboard/` 是按天查看的静态页面：顶部切换日期；"在做什么"一栏是状态条加活动时间线和列表，点任一时段会展开它的依据；下面是按类别和按项目的用时、应用状态泳道、键鼠每分钟热度、主要使用的应用，以及 AI 提问、浏览器页面停留、应用内信息、微信、剪贴板几个事件流。

- 打开：在项目根目录运行下面的命令，浏览器打开 `http://127.0.0.1:8765/`。只监听本机。
  ```powershell
  .venv\Scripts\python dashboard\serve.py
  ```
- 数据：`dashboard/build.py [日期 ...]` 把 `data/` 整理成 `dashboard/days/日期.js`，不给日期时处理所有日期。
- 位置卡片带 OSM 底图：`build.py` 会按当天点的范围选缩放级别，把缺的瓦片从 FOSSGIS 镜像下到 `data/tiles/`，之后离线用，`serve.py` 用 `/tiles/` 提供。没网时缺的瓦片就不画，卡片退回无底图的样子。

## 隐私

- `data/` 和 `dashboard/days/` 含键盘输入全文、剪贴板（可能有密码和 token）、聊天内容，已写入 `.gitignore`，不要放进任何公开位置。
- 上传前会检查 HF 仓库是否私有，不是私有则拒绝上传。

## 局限

- QQ、Codex 桌面端几乎不向 UI Automation 开放内容，只有窗口标题；Codex 的提问从会话文件取得。
- 飞书只能读到当前模块，读不到具体聊天或文档。
