# Proposal: 无线音频连接器替代方案（阶段 1：单箱低延迟 Wi-Fi 直推原型）

## Why

当前小米智能音箱 Pro（`OH2P`）不支持小米官方「无线音频连接器」私有协议，而传统蓝牙连接电脑存在明显延迟（150–250ms+），无法满足通过 HDMI 连接 Mac mini 观看电视/电影时的音画同步需求。

目前 `OH2P` 已刷入 `xiaoai-speaker` 补丁固件并通过 `4399` WebSocket 与 Mac mini 保持局域网长连接，但现有放音协议（`protocol.py` + `client-rust`）是为 TTS 短句设计的：每段 PCM 被序列化为 JSON 字节数组（体积膨胀 3 倍以上、CPU 解析负担重），且固定为 24 kHz 单声道与 200 ms `aplay` 缓冲，不适合持续低延迟影音推流。

本阶段先以零新增硬件成本，基于现有的单台 `OH2P` 与 Mac mini 跑通低延迟 Wi-Fi 音频直推原型，实测音质、延迟与「宗主」语音唤醒共存能力，为阶段 2（双箱立体声时钟同步）与阶段 3（电视外接采集）奠定契约基础。

## What Changes

1. **定义低延迟二进制 UDP 音频通道协议（`XAUD`）**：
   - 保留现有 `4399` WebSocket 用于控制信令与 24 kHz TTS 语音对话，新增 UDP 音频流通道（默认端口 `4400`）传输 48 kHz 16-bit 原始 PCM 帧（每帧 10 ms / 960 字节），消除 JSON 序列化与 TCP 队头阻塞。
   - 采用音箱端主动发送 UDP 注册/心跳包到 Mac mini 的方式建立通道，规避音箱入站防火墙限制。
2. **升级 `xiaoai-speaker` Rust 客户端**：
   - 在 `client-rust` 增加 `start_udp_audio` / `stop_udp_audio` RPC 与低缓冲 UDP jitter buffer 播放任务，将 `aplay` 缓冲压低至约 40 ms 级别，并在缓冲积压时主动丢弃过时帧以锁定低延迟。
3. **实现 Mac mini 音源采集推流与语音让路控制（`home-bot`）**：
   - 新增 `core/gateway/xiaoai/audio_bridge.py`，通过本机 `ffmpeg`（AVFoundation）读取虚拟声卡（如 `BlackHole 2ch`）并推送 48 kHz 单声道音频流到目标 `OH2P`。
   - 接入 `SpeakerDevice` 状态联动：当音箱进入「宗主」唤醒、监听或 AI 播报时自动暂停/静音无线音频推流，播报结束后恢复。
   - 在 `/gateway` 设备页暴露无线音频推流开关、可用声卡状态、延迟档位与自定义缓冲延时配置（`gateway_settings.json` 持久化），以及 Mac 系统声音输出设备一键切换（支持推流自动切至 `BlackHole`、停止后自动切回原设备）。

## Non-Goals

- 本阶段不实现双音箱左右声道拆流与主从时钟同步（留待阶段 2）。
- 本阶段不采购外置 USB 光纤 / HDMI ARC 采集硬件（留待阶段 3）。
- 本阶段不改动现有 ESP32 小智开发板的语音链路。

## Impact

- **Affected modules**: `xiaoai-speaker/client/client-rust/`、`core/gateway/xiaoai/`（新增 `audio_bridge.py`，更新 `protocol.py`、`server.py`、`device.py`、`control.py`）、`core/gateway/ui/pages/devices.js`、`tests/`。
- **Compatibility**: 旧版 `client` 不会崩溃，原有 4399 语音唤醒与 TTS 播报流程 100% 兼容。
