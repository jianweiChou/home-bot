# open-xiaoai Client（Rust）

音箱上跑的程序：把麦克风音频和小爱的事件（识别结果、播放状态）转给电脑上的 bridge，并执行 bridge 发来的指令（播放音频、运行脚本）。

- 源码来自 [coderzc/open-xiaoai](https://github.com/coderzc/open-xiaoai) 提交 `14e1034ba75698be7d3f331b9822b7043deaf032` 的 `packages/client-rust/`，在此基础上增加了 `OPEN_XIAOAI_TOKEN`（`Authorization: Bearer`）鉴权与低延迟 UDP `XAUD` 音频推流通道。
- 只放了编译需要的 `Cargo.toml`、`Cargo.lock`、`src/`。原项目的安装脚本（`boot.sh` 会从 gitee 下载 Client）没有放进来；安装用 [`../install_client.sh`](../install_client.sh)，开机脚本用 [`../init.sh`](../init.sh)。
- 许可证：MIT，见 [`../../LICENSE.open-xiaoai`](../../LICENSE.open-xiaoai)。

编译：`bash ../build_client.sh`（目标 `armv7-unknown-linux-gnueabihf.2.25`）。在 Mac 上编出来的 SHA-256 是 `f3a7f82f06533a32d84a5e4c460b2ab0ac88b4b54db51aec6f591d6c57e328ca`。
