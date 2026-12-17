use std::collections::VecDeque;
use std::net::SocketAddr;
use std::sync::{Arc, LazyLock};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::net::UdpSocket;
use tokio::sync::{Mutex, Notify};
use tokio::task::JoinHandle;
use tokio::time::interval;

use crate::base::AppError;
use crate::services::audio::config::AudioConfig;
use crate::services::audio::play::AudioPlayer;

pub const MAGIC: &[u8; 4] = b"XAUD";
pub const PROTOCOL_VERSION: u8 = 1;
pub const HEADER_LEN: usize = 20;

pub const FLAG_AUDIO: u8 = 0x01;
pub const FLAG_REGISTER: u8 = 0x02;
pub const FLAG_MUTE: u8 = 0x04;

fn default_udp_port() -> u16 {
    4400
}
fn default_sample_rate() -> u32 {
    48000
}
fn default_channels() -> u16 {
    1
}
fn default_bits_per_sample() -> u16 {
    16
}
fn default_frame_ms() -> u32 {
    10
}
fn default_period_size() -> u32 {
    480
}
fn default_buffer_size() -> u32 {
    9600
}
fn default_prebuffer_frames() -> usize {
    14
}
fn default_max_buffer_frames() -> usize {
    32
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct UdpAudioConfig {
    #[serde(default = "default_udp_port")]
    pub udp_port: u16,
    pub session_token: u32,
    #[serde(default = "default_sample_rate")]
    pub sample_rate: u32,
    #[serde(default = "default_channels")]
    pub channels: u16,
    #[serde(default = "default_bits_per_sample")]
    pub bits_per_sample: u16,
    #[serde(default = "default_frame_ms")]
    pub frame_ms: u32,
    #[serde(default = "default_period_size")]
    pub period_size: u32,
    #[serde(default = "default_buffer_size")]
    pub buffer_size: u32,
    #[serde(default = "default_prebuffer_frames")]
    pub prebuffer_frames: usize,
    #[serde(default = "default_max_buffer_frames")]
    pub max_buffer_frames: usize,
}

#[derive(Debug, PartialEq, Eq)]
pub struct AudioPacket<'a> {
    pub flags: u8,
    pub channels: u8,
    pub session_token: u32,
    pub seq: u32,
    pub timestamp_ms: u32,
    pub payload: &'a [u8],
}

pub fn encode_packet(
    flags: u8,
    channels: u8,
    session_token: u32,
    seq: u32,
    timestamp_ms: u32,
    payload: &[u8],
) -> Vec<u8> {
    let mut out = Vec::with_capacity(HEADER_LEN + payload.len());
    out.extend_from_slice(MAGIC);
    out.push(PROTOCOL_VERSION);
    out.push(flags);
    out.push(channels);
    out.push(0);
    out.extend_from_slice(&session_token.to_le_bytes());
    out.extend_from_slice(&seq.to_le_bytes());
    out.extend_from_slice(&timestamp_ms.to_le_bytes());
    out.extend_from_slice(payload);
    out
}

pub fn decode_packet(buf: &[u8]) -> Option<AudioPacket<'_>> {
    if buf.len() < HEADER_LEN {
        return None;
    }
    if &buf[0..4] != MAGIC || buf[4] != PROTOCOL_VERSION {
        return None;
    }
    let flags = buf[5];
    let channels = buf[6];
    let session_token = u32::from_le_bytes([buf[8], buf[9], buf[10], buf[11]]);
    let seq = u32::from_le_bytes([buf[12], buf[13], buf[14], buf[15]]);
    let timestamp_ms = u32::from_le_bytes([buf[16], buf[17], buf[18], buf[19]]);
    Some(AudioPacket {
        flags,
        channels,
        session_token,
        seq,
        timestamp_ms,
        payload: &buf[HEADER_LEN..],
    })
}

pub fn extract_server_host(ws_url: &str) -> Option<String> {
    let rest = ws_url
        .split_once("://")
        .map(|(_, after)| after)
        .unwrap_or(ws_url);
    let authority = rest.split('/').next()?;
    let host_port = authority.rsplit('@').next()?;
    if host_port.starts_with('[') {
        let end = host_port.find(']')?;
        return Some(host_port[1..end].to_string());
    }
    let host = host_port.split(':').next()?.trim();
    if host.is_empty() {
        None
    } else {
        Some(host.to_string())
    }
}

pub struct JitterBuffer {
    last_seq: Option<u32>,
    prebuffered: bool,
    prebuffer_frames: usize,
    max_buffer_frames: usize,
    queue: VecDeque<Vec<u8>>,
}

impl JitterBuffer {
    pub fn new(prebuffer_frames: usize, max_buffer_frames: usize) -> Self {
        let pre = prebuffer_frames.max(1);
        let max_f = max_buffer_frames.max(pre);
        Self {
            last_seq: None,
            prebuffered: false,
            prebuffer_frames: pre,
            max_buffer_frames: max_f,
            queue: VecDeque::with_capacity(max_f),
        }
    }

    pub fn push(&mut self, seq: u32, payload: Vec<u8>) -> bool {
        if let Some(last) = self.last_seq {
            let diff = seq.wrapping_sub(last) as i32;
            if diff <= 0 {
                return false;
            }
            if diff > 1 && diff <= 5 {
                let missing = (diff - 1) as usize;
                let frame_len = payload.len();
                for _ in 0..missing {
                    if self.queue.len() >= self.max_buffer_frames {
                        self.queue.pop_front();
                    }
                    self.queue.push_back(vec![0u8; frame_len]);
                }
            }
        }
        self.last_seq = Some(seq);
        if self.queue.len() >= self.max_buffer_frames {
            self.queue.pop_front();
        }
        self.queue.push_back(payload);
        if !self.prebuffered && self.queue.len() >= self.prebuffer_frames {
            self.prebuffered = true;
        }
        true
    }

    pub fn is_prebuffered(&self) -> bool {
        self.prebuffered
    }

    pub fn drain_ready(&mut self) -> Vec<Vec<u8>> {
        if !self.prebuffered {
            return Vec::new();
        }
        self.queue.drain(..).collect()
    }

    pub fn clear(&mut self) {
        self.queue.clear();
        self.prebuffered = false;
        self.last_seq = None;
    }

    pub fn len(&self) -> usize {
        self.queue.len()
    }
}

struct ActiveTasks {
    recv_task: JoinHandle<()>,
    play_task: JoinHandle<()>,
    keepalive_task: JoinHandle<()>,
}

pub struct UdpAudioManager {
    server_host: Arc<Mutex<Option<String>>>,
    tasks: Arc<Mutex<Option<ActiveTasks>>>,
}

static INSTANCE: LazyLock<UdpAudioManager> = LazyLock::new(UdpAudioManager::new);

impl UdpAudioManager {
    fn new() -> Self {
        Self {
            server_host: Arc::new(Mutex::new(None)),
            tasks: Arc::new(Mutex::new(None)),
        }
    }

    pub fn instance() -> &'static Self {
        &INSTANCE
    }

    pub async fn set_server_host(&self, ws_url: &str) {
        let host = extract_server_host(ws_url);
        *self.server_host.lock().await = host;
    }

    pub async fn stop(&self) {
        if let Some(active) = self.tasks.lock().await.take() {
            active.recv_task.abort();
            active.play_task.abort();
            active.keepalive_task.abort();
            let _ = AudioPlayer::instance().stop().await;
        }
    }

    pub async fn start(&self, config: UdpAudioConfig) -> Result<(), AppError> {
        self.stop().await;

        let host = self
            .server_host
            .lock()
            .await
            .clone()
            .ok_or("server host not set")?;

        let remote: SocketAddr = format!("{}:{}", host, config.udp_port).parse()?;
        let socket = UdpSocket::bind("0.0.0.0:0").await?;
        socket.connect(remote).await?;
        let socket = Arc::new(socket);

        let audio_cfg = AudioConfig {
            pcm: "noop".into(),
            channels: config.channels,
            bits_per_sample: config.bits_per_sample,
            sample_rate: config.sample_rate,
            period_size: config.period_size,
            buffer_size: config.buffer_size,
        };
        AudioPlayer::instance().start(Some(audio_cfg)).await?;

        let reg_pkt = encode_packet(
            FLAG_REGISTER,
            config.channels as u8,
            config.session_token,
            0,
            0,
            &[],
        );
        let _ = socket.send(&reg_pkt).await;

        let jitter = Arc::new(Mutex::new(JitterBuffer::new(
            config.prebuffer_frames,
            config.max_buffer_frames,
        )));
        let notify = Arc::new(Notify::new());
        let token = config.session_token;

        let recv_sock = Arc::clone(&socket);
        let recv_jitter = Arc::clone(&jitter);
        let recv_notify = Arc::clone(&notify);
        let recv_task = tokio::spawn(async move {
            let mut buf = [0u8; 4096];
            while let Ok(n) = recv_sock.recv(&mut buf).await {
                if let Some(pkt) = decode_packet(&buf[..n]) {
                    if pkt.session_token != token {
                        continue;
                    }
                    if pkt.flags == FLAG_MUTE {
                        recv_jitter.lock().await.clear();
                    } else if pkt.flags == FLAG_AUDIO && !pkt.payload.is_empty() {
                        let ready = {
                            let mut guard = recv_jitter.lock().await;
                            guard.push(pkt.seq, pkt.payload.to_vec()) && guard.is_prebuffered()
                        };
                        if ready {
                            recv_notify.notify_one();
                        }
                    }
                }
            }
        });

        let play_jitter = Arc::clone(&jitter);
        let play_notify = Arc::clone(&notify);
        let play_task = tokio::spawn(async move {
            loop {
                play_notify.notified().await;
                loop {
                    let frames = { play_jitter.lock().await.drain_ready() };
                    if frames.is_empty() {
                        break;
                    }
                    for bytes in frames {
                        if AudioPlayer::instance().play(bytes).await.is_err() {
                            return;
                        }
                    }
                }
            }
        });

        let ka_sock = Arc::clone(&socket);
        let ka_channels = config.channels as u8;
        let keepalive_task = tokio::spawn(async move {
            let mut ticker = interval(Duration::from_secs(2));
            let pkt = encode_packet(FLAG_REGISTER, ka_channels, token, 0, 0, &[]);
            loop {
                ticker.tick().await;
                if ka_sock.send(&pkt).await.is_err() {
                    break;
                }
            }
        });

        *self.tasks.lock().await = Some(ActiveTasks {
            recv_task,
            play_task,
            keepalive_task,
        });
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn packet_round_trip_and_invalid_magic() {
        let pkt = encode_packet(FLAG_AUDIO, 1, 0x12345678, 42, 999, &[1, 2, 3, 4]);
        assert_eq!(pkt.len(), HEADER_LEN + 4);
        let decoded = decode_packet(&pkt).expect("valid packet");
        assert_eq!(decoded.flags, FLAG_AUDIO);
        assert_eq!(decoded.channels, 1);
        assert_eq!(decoded.session_token, 0x12345678);
        assert_eq!(decoded.seq, 42);
        assert_eq!(decoded.timestamp_ms, 999);
        assert_eq!(decoded.payload, &[1, 2, 3, 4]);

        assert!(decode_packet(b"short").is_none());
        let mut bad = pkt.clone();
        bad[0] = b'Z';
        assert!(decode_packet(&bad).is_none());
    }

    #[test]
    fn jitter_buffer_prebuffers_drops_ooo_caps_backlog_and_conceals_small_gaps() {
        let mut jb = JitterBuffer::new(3, 4);
        assert!(jb.push(1, vec![1, 1]));
        assert!(jb.drain_ready().is_empty());
        assert!(jb.push(2, vec![2, 2]));
        assert!(jb.drain_ready().is_empty());
        assert!(!jb.push(2, vec![99, 99])); // duplicate dropped
        assert!(!jb.push(1, vec![98, 98])); // out of order dropped
        assert!(jb.push(3, vec![3, 3]));

        // Max buffer 4: pushing 4, 5, 6 drops oldest (1, 2)
        assert!(jb.push(4, vec![4, 4]));
        assert!(jb.push(5, vec![5, 5]));
        assert!(jb.push(6, vec![6, 6]));
        assert_eq!(jb.len(), 4);
        assert_eq!(
            jb.drain_ready(),
            vec![vec![3, 3], vec![4, 4], vec![5, 5], vec![6, 6]]
        );
        assert!(jb.drain_ready().is_empty());
        assert!(jb.is_prebuffered());

        // Small gap (6 -> 8) inserts 1 concealment silence frame and stays ready
        assert!(jb.push(8, vec![8, 8]));
        assert_eq!(jb.drain_ready(), vec![vec![0, 0], vec![8, 8]]);

        jb.clear();
        assert!(!jb.is_prebuffered());
    }

    #[test]
    fn extract_host_from_ws_url() {
        assert_eq!(
            extract_server_host("ws://192.168.31.175:4399"),
            Some("192.168.31.175".into())
        );
        assert_eq!(
            extract_server_host("wss://home.local:4399/ws"),
            Some("home.local".into())
        );
        assert_eq!(
            extract_server_host("ws://[fe80::1]:4399"),
            Some("fe80::1".into())
        );
    }
}
