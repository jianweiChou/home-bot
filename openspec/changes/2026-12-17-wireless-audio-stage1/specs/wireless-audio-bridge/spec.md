# Specification: Low-Latency Wireless Audio Bridge (Stage 1)

## ADDED Requirements

### Requirement: Binary UDP Audio Stream Protocol (`XAUD`)
The speaker link and Rust client SHALL support a low-latency binary UDP audio stream (`XAUD` v1) negotiated over the existing `4399` WebSocket via `start_udp_audio` and `stop_udp_audio` RPCs, keeping existing TTS `start_play` / `Stream(tag="play")` paths intact.

#### Scenario: Negotiating and streaming 48kHz PCM over UDP
- **WHEN** the server sends `start_udp_audio` with a `session_token`, `udp_port`, and `48000 Hz` `1 ch` `16-bit` audio parameters
- **THEN** the speaker client opens a UDP socket, sends registration/keepalive packets (`flags=0x02`) carrying `session_token` to the server's UDP port, and plays incoming `XAUD` audio frames (`flags=0x01`) through `aplay` with bounded jitter buffering

#### Scenario: Dropping stale or out-of-order frames
- **WHEN** UDP frames arrive out of order (`seq <= last_seq`) or jitter buffer backlog exceeds the configured cap
- **THEN** the speaker client discards out-of-order packets and drops oldest queued frames to keep playback latency bounded

### Requirement: Voice Priority Preemption and Auto-Resume
Wireless audio streaming SHALL yield immediately when the speaker handles local voice wake-up or AI speech, and automatically resume once the speaker returns to `idle`.

#### Scenario: Interrupting wireless audio on voice wake-up
- **WHEN** the audio bridge is actively streaming to a speaker and the user wakes the speaker ("宗主" or agent call name)
- **THEN** the audio bridge immediately suspends UDP audio transmission and releases the speaker's audio player for TTS playback, and automatically resumes streaming after the speaker returns to `idle`

### Requirement: Mac Audio Capture Source and Gateway Control
The server SHALL provide an audio bridge controller (`core/gateway/xiaoai/audio_bridge.py`) capable of listing macOS input devices, streaming captured audio via `ffmpeg`, and exposing start/stop/status controls in the `/gateway` devices API without breaking when virtual audio drivers are absent.

#### Scenario: Missing virtual audio device diagnostic
- **WHEN** an operator checks bridge status or starts streaming on a host without a virtual audio input device (such as BlackHole) installed
- **THEN** the control API returns a clear diagnostic message without crashing the gateway or speaker voice service

### Requirement: Persistent Web Audio Bridge Settings and Mac Output Switching
The gateway SHALL persist wireless audio bridge settings (`audio_bridge_settings` in `gateway_settings.json`), support custom buffering (`prebuffer_ms`, `buffer_ms`, `max_buffer_ms`), non-negative audio sync delay (`extra_delay_ms`), and expose Mac default audio output device switching (`mac_audio_output`) on the `/gateway` UI with optional automatic switching on stream start/stop.

#### Scenario: Saving custom latency settings and applying live
- **WHEN** an operator saves `set_audio_bridge_settings` with custom `prebuffer_ms`, `buffer_ms`, `max_buffer_ms`, or `extra_delay_ms`
- **THEN** the gateway validates bounds, persists the settings to `gateway_settings.json`, and updates active streaming behavior without requiring a server restart

#### Scenario: Switching Mac default output device via gateway
- **WHEN** an operator invokes `mac_audio_output` or enables `auto_switch_output` when starting/stopping wireless streaming
- **THEN** the gateway switches macOS default output device cleanly (and restores the previous output device on stream stop when auto-switched)
