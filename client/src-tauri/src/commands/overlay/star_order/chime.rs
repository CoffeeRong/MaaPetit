/// 在工作线程同步播放，不切换前台窗口或调整系统音量。
#[cfg(windows)]
pub(super) fn play(volume: u8) -> Result<(), String> {
    #[link(name = "winmm")]
    extern "system" {
        fn PlaySoundW(sound: *const u16, module: *mut std::ffi::c_void, flags: u32) -> i32;
    }

    const SND_NODEFAULT: u32 = 0x0002;
    const SND_MEMORY: u32 = 0x0004;
    const SND_NOSTOP: u32 = 0x0010;
    let flags = SND_MEMORY | SND_NODEFAULT | SND_NOSTOP;
    let wav = chime_wav(volume);
    // SAFETY: SND_MEMORY 读取完整的 WAV。未设 SND_ASYNC，返回前缓冲区始终有效。
    let played = unsafe { PlaySoundW(wav.as_ptr().cast(), std::ptr::null_mut(), flags) };
    if played == 0 {
        return Err("星订单提示音播放失败".into());
    }
    Ok(())
}

#[cfg(not(windows))]
pub(super) fn play(_volume: u8) -> Result<(), String> {
    Err("星订单提示音仅支持 Windows".into())
}

#[cfg(any(windows, test))]
fn chime_wav(volume: u8) -> Vec<u8> {
    use std::f64::consts::{PI, TAU};

    const RATE: u32 = 24_000;
    const SAMPLES: u32 = RATE * 7 / 4;
    const DATA_BYTES: u32 = SAMPLES * 2;

    fn note(t: f64, hz: f64) -> f64 {
        if t <= 0.0 {
            return 0.0;
        }
        let attack = 0.5 - 0.5 * (PI * (t / 0.018).min(1.0)).cos();
        let phase = TAU * hz * t;
        attack * (-6.8 * t).exp() * (phase.sin() + 0.12 * (2.0 * phase).sin())
    }

    let mut wav = Vec::with_capacity(44 + DATA_BYTES as usize);
    wav.extend_from_slice(b"RIFF");
    wav.extend_from_slice(&(36 + DATA_BYTES).to_le_bytes());
    wav.extend_from_slice(b"WAVEfmt ");
    wav.extend_from_slice(&16u32.to_le_bytes()); // PCM 格式块长度
    wav.extend_from_slice(&1u16.to_le_bytes()); // PCM
    wav.extend_from_slice(&1u16.to_le_bytes()); // 单声道
    wav.extend_from_slice(&RATE.to_le_bytes());
    wav.extend_from_slice(&(RATE * 2).to_le_bytes());
    wav.extend_from_slice(&2u16.to_le_bytes());
    wav.extend_from_slice(&16u16.to_le_bytes());
    wav.extend_from_slice(b"data");
    wav.extend_from_slice(&DATA_BYTES.to_le_bytes());
    // C5、E5 依次轻起，保留前音余韵，末尾淡出到静音。
    for i in 0..SAMPLES {
        let t = f64::from(i % RATE) / f64::from(RATE);
        let tones = note(t - 0.006, 523.25) + note(t - 0.206, 659.25);
        let fade = ((0.744 - t) / 0.045).clamp(0.0, 1.0);
        let sample =
            ((0.34 * f64::from(volume.min(100)) / 100.0) * tones * fade * f64::from(i16::MAX))
                .round() as i16;
        wav.extend_from_slice(&sample.to_le_bytes());
    }
    wav
}

#[cfg(test)]
mod tests {
    use super::chime_wav;

    #[test]
    fn chime_rings_twice_with_a_quarter_second_gap() {
        let wav = chime_wav(50);
        assert_eq!(&wav[..4], b"RIFF");
        assert_eq!(&wav[8..16], b"WAVEfmt ");
        assert_eq!(&wav[20..24], &[1, 0, 1, 0]); // PCM, mono
        assert_eq!(&wav[34..36], &16u16.to_le_bytes());
        assert_eq!(&wav[36..40], b"data");
        let rate = u32::from_le_bytes(wav[24..28].try_into().unwrap());
        let bytes = u32::from_le_bytes(wav[40..44].try_into().unwrap());
        assert_eq!(44 + bytes as usize, wav.len());
        assert_eq!(bytes * 1000, rate * 2 * 1750);
        let pcm = &wav[44..];
        assert_eq!(&pcm[..36000], &pcm[48000..]);
        assert!(pcm[36000..48000].iter().all(|&b| b == 0));
    }

    #[test]
    fn chime_has_a_moderate_peak_and_silent_edges() {
        let wav = chime_wav(50);
        let pcm = &wav[44..];
        let peak = pcm
            .as_chunks::<2>()
            .0
            .iter()
            .map(|&sample| i16::from_le_bytes(sample).unsigned_abs())
            .max()
            .unwrap();
        let level = f64::from(peak) / f64::from(i16::MAX);
        assert!((0.16..=0.20).contains(&level), "peak = {level}");
        assert!(pcm[..240].iter().all(|&b| b == 0));
        assert!(pcm[pcm.len() - 240..].iter().all(|&b| b == 0));
    }
}
