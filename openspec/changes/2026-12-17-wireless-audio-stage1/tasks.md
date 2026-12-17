# Tasks: wireless-audio-stage1

## Stage 1.1: 本机前置环境准备（人工/Homebrew 确认）

- [x] 1.1 安装 Mac 虚拟声卡 `blackhole-2ch`（用于无采集卡直采 Mac 系统声音）
- [x] 1.2 安装 Rust 交叉编译工具链（`rustup` + `armv7-unknown-linux-gnueabihf` + `zig` + `cargo-zigbuild`），验证能编译出 `xiaoai-speaker` 的 ARMv7 `client`

## Stage 1.2: 音箱端 Rust 客户端低延迟通道（`xiaoai-speaker`）

- [x] 2.1 在 `client-rust/Cargo.toml` 启用 `tokio` 的 `net` 特性，新增 `XAUD` 二进制包编解码与 jitter buffer 模块，并补充 `cargo test` 单元测试（3 项通过）
- [x] 2.2 在 `client-rust/src/services/audio/play.rs` 支持按指定 `AudioConfig` 低缓冲启动/停止与非阻塞写入
- [x] 2.3 在 `client-rust/src/bin/client.rs` 注册 `start_udp_audio` / `stop_udp_audio` RPC，实现 UDP 注册保活与防积压播放循环，并交叉编译生成新 `client`（SHA-256 已更新至 `install.py`）

## Stage 1.3: Mac 端采集推流与语音共存控制（`home-bot`）

- [x] 3.1 新建 `core/gateway/xiaoai/audio_bridge.py`：实现 `XAUD` 封包、UDP 推流服务端（port `4400`）、`ffmpeg` AVFoundation 设备枚举与音频采集管道
- [x] 3.2 在 `core/gateway/xiaoai/protocol.py`、`device.py`、`server.py` 与 `control.py` 接入 `start_udp_audio` / `stop_udp_audio` 联动及语音唤醒抢占让路/自动恢复逻辑
- [x] 3.3 更新 `core/gateway/ui/pages/devices.js`，在音箱卡片增加「无线音频推流」输入源选择、开关按钮与状态提示

## Stage 1.4: 测试与真机验证

- [x] 4.1 新增 `tests/test_xiaoai_audio_bridge.py`，在隔离环境验证 `XAUD` 协议、UDP 注册路由、语音抢占让路与设备枚举异常处理（202 项通过）
- [ ] 4.2 将新编译的 `client` 推送到 `OH2P`（`192.168.31.42`）并实测 Mac（HDMI 连电视）播电影时的延迟、连续稳定性与喊「宗主」打断恢复
- [x] 4.3 支持在 `/gateway` 网页直接切换 Mac 默认系统输出设备（含推流联动自动切换/还原）与持久化配置推流缓冲及额外延时参数（`audio_bridge_settings`）
