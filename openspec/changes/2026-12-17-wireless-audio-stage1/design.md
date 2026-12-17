# Design: 无线音频连接器替代方案（阶段 1）

## 1. 架构与控制/数据平面分离

```
Mac 系统声音 (BlackHole 2ch)
   └─▶ HomeBotAudio.app (macOS AVFoundation + 独立 TCC 麦克风权限) / ffmpeg fallback
         └─▶ home-bot audio_bridge (UDP :4400, XAUD 二进制帧 + 全静音检测)
               ── 5GHz Wi-Fi ──▶ OH2P client-rust (Jitter Buffer ~60ms) ──▶ aplay (--buffer-size 4800)
                                        ▲
   4399 WebSocket (控制与语音) ─────────┴─ start_udp_audio / stop_udp_audio / 语音抢占让路
```

### 设计原则
- **控制面与语音面留在 WebSocket (`4399`)**：鉴权（`OPEN_XIAOAI_TOKEN`）、会话协商、语音唤醒录音、24 kHz TTS 播报继续走原有 `SpeakerLink`。
- **连续影音流走 UDP (`4400`)**：避免 JSON 数组序列化与 TCP 重传队头阻塞导致的卡顿累积；每帧仅 20 字节固定头 + 960 字节 PCM（约 768 kbps，局域网带宽占比极低）。

---

## 2. 4 项标准化契约

### 2.1 接口与数据契约（Interface & Schema）

1. **WebSocket 控制 RPC（Mac → 音箱）**：
   - `start_udp_audio` 请求 payload：
     ```json
     {
       "udp_port": 4400,
       "session_token": 305419896,
       "sample_rate": 48000,
       "channels": 1,
       "bits_per_sample": 16,
       "frame_ms": 10,
       "period_size": 480,
       "buffer_size": 1920
     }
     ```
   - `stop_udp_audio`：无参数，停止 UDP 接收任务并关闭音频推流用的 `aplay`。
2. **UDP 二进制包结构（Little-Endian，固定 20 字节头部）**：

| 偏移 | 长度 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| `0` | 4B | `magic` | 固定 `b"XAUD"` |
| `4` | 1B | `version` | 协议版本 `1` |
| `5` | 1B | `flags` | `0x01`: 音频帧；`0x02`: 音箱注册/保活包；`0x04`: 静音帧 |
| `6` | 1B | `channels` | `1`（阶段 1 单声道） |
| `7` | 1B | `reserved` | `0` |
| `8` | 4B | `session_token` | `uint32`，由 `start_udp_audio` 下发，防串包 |
| `12` | 4B | `seq` | `uint32`，单调递增帧序号 |
| `16` | 4B | `timestamp_ms` | `uint32`，发送端相对毫秒时间戳（为阶段 2 对时预留） |
| `20` | NB | `payload` | `s16le` PCM（48 kHz 单声道 10 ms = 960 bytes）；注册包为空 |

3. **UDP 通道建立（音箱主动外连）**：
   - 音箱收到 `start_udp_audio` 后，向当前 WebSocket 对端 IP（Mac mini）的 `udp_port` 立即发送 `flags=0x02` 注册包（并每 2 秒发一次保活包）。
   - Mac 端 `UdpAudioServer` 校验 `session_token` 匹配后，记录该音箱的 `(remote_ip, remote_port)` 并开始回推 `flags=0x01` 音频帧。

### 2.2 错误模型与兜底策略（Failure & Fallback）

1. **语音优先抢占（Coexistence）**：
   - `SpeakerDevice` 进入唤醒/监听/思考/AI 播报前，通知 `audio_bridge` 挂起推流并发送 `stop_udp_audio` 释放声卡（避免 `48 kHz aplay` 与 `24 kHz TTS aplay` 冲突或抢占 `AudioPlayer` 单例）。
   - 待 `SpeakerDevice` 回到 `idle` 并等待播放队列彻底排空后，自动重新下发 `start_udp_audio` 恢复无线推流。
2. **网络抖动与丢包防护**：
   - 音箱端 Jitter Buffer 目标预热水位 `30 ms`（3 帧），最大积压上限 `80 ms`（8 帧）；超过上限时丢弃队首旧帧，防止延迟无限爬升。
   - 收到 `seq <= last_seq` 的乱序/重复包直接丢弃。
3. **版本与环境降级**：
   - 若音箱运行旧版 `client` 返回 `command not found`，`audio_bridge` 返回明确中文错误提示“音箱客户端版本过低，请先更新 client”，不中断语音服务。
   - 若 Mac 未安装虚拟声卡（如未安装 BlackHole），网关接口返回明确提示与检测状态，不抛出未捕获异常。

### 2.3 向后兼容与可替换性

- 原有 `start_play`、`stop_play`、`Stream(tag="play")` 完全保留不变。
- `audio_bridge.py` 通过抽象的 `AudioSource` 读取音频流（默认基于 `ffmpeg -f avfoundation`），后续阶段 3 可零侵入切换为 USB 光纤/采集卡输入设备或测试文件源。

### 2.4 独立可测性

- **Python 侧**：`XAUD` 封包/解包、UDP 注册表路由、语音状态抢占挂起与恢复逻辑通过内存 FakeSocket / FakeDevice 单元测试，无需真实音箱与真实声卡即可在隔离环境运行。
- **Rust 侧**：`XAUD` 头部解析、乱序包过滤及 jitter buffer 水位裁剪在 `client-rust` 中编写 `#[cfg(test)]` 单元测试。

---

## 3. 延迟预算（阶段 1 目标）

| 环节 | 预估耗时 |
| :--- | :--- |
| Mac 虚拟声卡 + `ffmpeg` 10ms 分帧 | ~10–15 ms |
| 5GHz Wi-Fi UDP 传输 | ~2–5 ms |
| 音箱 Jitter Buffer（3 帧预热） | ~30 ms |
| 音箱 `aplay` ALSA 硬件缓冲（`1920` samples @ 48 kHz） | ~40 ms |
| **合计端到端预估延迟** | **~80–90 ms** |

## 4. 网页控制台可配项与 Mac 系统输出管理

1. **Mac 输出设备切换（`core/gateway/xiaoai/mac_audio.py` + `tools/audio_device.c`）**：
   - 通过原生 CoreAudio helper（`homebot-audio-dev`）列出 Mac 输出设备并切换 `kAudioHardwarePropertyDefaultOutputDevice`。
   - 网关动作 `mac_audio_output` 支持页面随时一键切换默认系统输出（如 `BlackHole 2ch` / `TCL SMART TV` / `Mac mini 扬声器`），不依赖音箱是否在线。
   - 若开启 `auto_switch_output`（默认开启），开启推流时自动记录原输出 UID 并切至目标虚拟声卡，停止推流或断连时自动切回原设备。
2. **延迟与缓冲配置持久化（`data/gateway_settings.json` → `"audio_bridge_settings"`）**：
   - 支持 3 档快捷预设（`low` / `balanced` / `stable`）与 `custom` 自定义参数：`prebuffer_ms` (`20..300`)、`buffer_ms` (`30..300`)、`max_buffer_ms` (`60..500`)、`extra_delay_ms` (`0..500`)、`auto_switch_output` (`bool`)。
   - `extra_delay_ms` 通过发送端环形帧队列实现音频正向延时，用于电视画面慢于音箱出声时的同步微调；实时采集路径物理上无法对未发生音频做全局负延迟，页面以明确提示引导使用极小缓冲或本地播放器音轨提前。
   - 网关动作 `set_audio_bridge_settings` 持久化配置并在推流运行中自动热应用。
