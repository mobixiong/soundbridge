# SoundBridge

**把 Android 手机变成 Windows 电脑的低延迟无线音响与麦克风。**

零编解码延迟 · 单 UDP 端口 · 双向音频 · 信任免确认 · 局域网/在线双通道自动更新。

![SoundBridge PC UI](docs/ui_connected.png)

---

## 核心特性

- **极低延迟、零编解码开销**：直接传输 `48 kHz / 16-bit PCM`（每包 320 采样 = `6.67 ms`，立体声约 `1.5 Mbps`），完美适配局域网与 USB 共享网络。
- **单向 / 双向自由切换**：
  - **音响模式（PC → 手机）**：WASAPI 环回采集电脑系统声音，原生支持 5.1 / 7.1 环绕耳机自动下混、非 48 kHz 设备相位连续流式重采样，手机可直连蓝牙/有线耳机收听。
  - **麦克风模式（手机 → PC）**：手机 48 kHz 采集并注入虚拟声卡（如 VB-Cable），支持「原始裸音」与「语音降噪（开会）」双模式切换。
  - **双向模式**：同时开启音响 + 麦克风，PC 与手机两端均可随时热切换角色。
- **开箱即用的桌面体验**：
  - 独立 `pythonw` 无黑框启动 + 系统托盘常驻（含连接绿点图标、快捷静音/闭麦/断开）。
  - 记住上次所选音频设备、音量/增益、噪声门与延迟档位。
  - Windows 防火墙 UDP `47120` 自动检测与一键放行。
- **稳健的音频链路与 DSP**：
  - 3 档可调抖动缓冲：**极速（~13 ms）** / **标准（~27 ms）** / **稳定（~53 ms）**，实时同步双端。
  - 电脑 → 手机独立音量（0%–150%）与静音；手机 → 电脑麦克风增益（0%–200%）、平滑噪声门与双端同步闭麦。
  - 手机端自动处理系统音频焦点（来电/刷短视频自动暂停，结束自动恢复），息屏持有 `WakeLock` + 低延迟 `WifiLock` 不掉线。
  - 内置**音画同步补偿助手**，自动估算含蓝牙 A2DP 在内的全链路延迟并生成 `mpv` / PotPlayer / VLC 补偿参数。
- **信任免确认 & 穿墙兜底**：
  - 首次 6 位配对码确认后可勾选「记住设备」，后续自动重连免弹窗，双端随时可取消信任。
  - 支持 PC / 手机双向「手动输入 IP」直连，无视路由器禁广播环境。
- **双通道自动更新**：
  - 兼容 GitHub Releases API 与自托管静态 `latest.json`（含 SHA-256 校验）。
  - 支持 **PC 局域网直推 APK**，手机无需翻越外网即可 1 秒拉取更新并安装。

---

## 目录结构

```text
soundbridge/
├── pc/                       # Windows 端（Python 3.10+ / PySide6 / PyAudioWPatch）
│   ├── launcher.pyw          # 无 CMD 黑框启动入口
│   ├── main.py               # 命令行入口
│   ├── create_shortcut.ps1   # 一键创建带图标的桌面快捷方式
│   ├── soundbridge/          # 核心包（协议、网络、音频 DSP、引擎、GUI、自动更新）
│   └── tests/                # 单元测试与端到端 UDP 集成测试
├── android/                  # Android 端（Kotlin / Jetpack Compose / minSdk 26）
├── docs/                     # 界面预览图
├── release.ps1               # 一键编译签名、打包与发布脚本
└── release.example.json      # 自托管静态更新服务器配置模板
```

---

## 快速开始

### 1. Windows 电脑端

需要 **Python 3.10+**（Windows 10 / 11）：

```powershell
cd pc
python -m pip install -r requirements.txt
# 创建桌面快捷方式（无黑框 + 专属图标）
.\create_shortcut.ps1
```

也可以直接运行 `pc\run.bat` 或 `pythonw pc\launcher.pyw`。

> **虚拟声卡推荐（可选）**：
> - 若要使用「手机当电脑麦克风」，或希望电脑本身静音、仅让手机出声避免回声，建议安装免费虚拟声卡 [VB-Cable](https://vb-audio.com/Cable/)。
> - 安装后，在 SoundBridge 中把「手机麦克风注入到」选为 `CABLE Input`，然后在会议/录音软件中选择 `CABLE Output` 即可。

### 2. Android 手机端

直接安装 Releases 中的 `SoundBridge-x.y.z.apk`，或从源码自行构建（需要 JDK 17 与 Android SDK 35）：

```powershell
cd android
.\gradlew.bat assembleDebug
adb install -r app\build\outputs\apk\debug\app-debug.apk
```

### 3. 连接使用

1. 确保电脑与手机在同一局域网（或通过手机 **USB 共享网络** 走有线，延迟更低更稳）。
2. 启动电脑端与手机端；如电脑侧栏提示防火墙未放行，点「一键放行防火墙端口」（放行 UDP `47120`）。
3. 在电脑端或手机端点击连接，首次核对 6 位配对码并勾选「记住这台电脑」即可自动免确认重连。

---

## 线路协议

单 UDP 端口 `47120` 同时承载设备发现、配对、控制、心跳与音频流。所有多字节字段采用小端序，固定 20 字节包头：

```text
magic(2: "SB") | version(1) | type(1) | seq(4) | tsMs(8) | flags(1) | reserved(1) | len(2)
```

| 类型 | 编码 | 说明 |
| --- | --- | --- |
| `HELLO_PC` / `HELLO_PHONE` | `0x01` / `0x02` | 局域网广播 + 单播保活与设备信息 |
| `PAIR_OFFER` / `ACCEPT` / `REJECT` | `0x03`–`0x05` | 6 位配对码与信任令牌协商 |
| `CONTROL` | `0x06` | JSON 控制（角色切换、静音同步、延迟档位、主动连机、局域网更新通知） |
| `AUDIO` | `0x07` | 48 kHz 16-bit PCM（音响立体声 1280 B / 麦克风单声道 640 B，独立序号） |
| `PING` / `PONG` | `0x08` / `0x09` | RTT 往返测速 |
| `STATS` | `0x0A` | 手机缓冲、欠载/迟到、输出路由与状态纠偏 |
| `BYE` | `0x0B` | 主动断开通知 |

两端实现严格对齐：[`pc/soundbridge/protocol.py`](pc/soundbridge/protocol.py) 与 [`android/.../Protocol.kt`](android/app/src/main/java/com/soundbridge/app/Protocol.kt)。

---

## 测试与发版

### 运行 PC 端测试

```powershell
cd pc
python -m unittest discover -s tests -v
```

### 固定签名与自托管自动更新（可选）

1. 复制 `release.example.json` 为 `release.local.json`（已被 `.gitignore` 忽略），填入你自己的静态托管服务器信息；
2. 可在 `android/signing.properties`（同样被忽略）中配置固定 Android `keystore`，确保后续自动更新原地覆盖安装不发生签名冲突；
3. 执行一键发版脚本：

```powershell
.\release.ps1 -BumpPatch -Notes "本次更新说明"
```

---

## 常见问题

- **手机连蓝牙耳机时同时开「麦克风」，为什么音响音质变差？**
  这是蓝牙协议的硬件限制：一旦启用麦克风录音，蓝牙会从高质量单向 **A2DP** 切到双向通话 **HFP**（8/16 kHz 单声道）。仅开启「音响」时完全不受影响。
- **用蓝牙耳机看电脑视频有 200ms 左右延迟怎么办？**
  蓝牙 A2DP 自身通常有 150–300 ms 延迟。直接复制 SoundBridge 界面上的「音画同步补偿」命令（`mpv`）或毫秒数填入 PotPlayer / VLC 即可完美对齐。
- **局域网里搜不到对方怎么办？**
  先点击电脑侧栏的「一键放行防火墙端口」；如果仍搜不到（常见于公司/校园 Wi-Fi 隔离广播），点击「+ 手动连接 IP」直接输入对方局域网 IP 即可连通。

---

## License

[MIT](LICENSE)
