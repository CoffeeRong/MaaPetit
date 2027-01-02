//! Opt-in replay of the BGR frames delivered by a single subscription.
//! One explicit copy before replying. The encoder never borrows the mapping.
use jpeg_encoder::{ColorType, Encoder};
use std::{
    fs::{self, File},
    io::{self, BufWriter, Write},
    path::PathBuf,
    sync::mpsc::{self, Receiver, SyncSender},
    thread,
};
use windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};

struct Sample {
    index: u64,
    stamp: i64,
    ready: i64,
    copied: i64,
    pixels: Vec<u8>,
}

pub(super) struct Recording {
    free: Receiver<Vec<u8>>,
    jobs: SyncSender<Sample>,
    index: u64,
}

fn counter() -> i64 {
    let mut value = 0;
    // SAFETY: the output points to a valid counter for the duration of the call.
    unsafe { QueryPerformanceCounter(&mut value) }.expect("Windows performance counter");
    value
}

impl Recording {
    pub fn start(id: u64, size: (u32, u32)) -> Option<Self> {
        let root = PathBuf::from(std::env::var_os("MAAPETIT_PROFILE_FRAMES")?);
        if !root.is_absolute() {
            log::warn!("MAAPETIT_PROFILE_FRAMES requires an absolute directory");
            return None;
        }
        let dir = root.join(format!("{}-{id:016x}", std::process::id()));
        let (recycle, free) = mpsc::sync_channel(2);
        let (jobs, frames) = mpsc::sync_channel(2);
        let (w, h) = size;
        // Refuse unreasonable recording sizes without affecting capture itself.
        let bytes = w as usize * h as usize * 3;
        if bytes > 32 * 1024 * 1024 {
            log::warn!("skipping oversized profile recording {w}x{h}");
            return None;
        }
        for _ in 0..2 {
            recycle.try_send(vec![0; bytes]).ok()?;
        }
        let worker = thread::Builder::new()
            .name("frame-recorder".into())
            .spawn(move || {
                if let Err(error) = encode(dir, (w as u16, h as u16), frames, recycle) {
                    log::warn!("frame recording failed: {error}");
                }
            });
        if let Err(error) = worker {
            log::warn!("cannot start frame recording: {error}");
            return None;
        }
        Some(Self {
            free,
            jobs,
            index: 0,
        })
    }

    pub fn submit(&mut self, stamp: i64, frame: &[u8]) {
        let ready = counter();
        self.index += 1;
        let Ok(mut pixels) = self.free.try_recv() else {
            return;
        };
        pixels.copy_from_slice(frame);
        let _ = self.jobs.try_send(Sample {
            index: self.index,
            stamp,
            ready,
            copied: counter(),
            pixels,
        });
    }
}

fn encode(
    dir: PathBuf,
    (width, height): (u16, u16),
    frames: Receiver<Sample>,
    recycle: SyncSender<Vec<u8>>,
) -> io::Result<()> {
    fs::create_dir(&dir)?;
    let mut frequency = 0;
    // SAFETY: the output points to a valid integer.
    unsafe { QueryPerformanceFrequency(&mut frequency) }?;
    let mut movie = BufWriter::new(File::create(dir.join("frames.mjpg"))?);
    let mut times = BufWriter::new(File::create(dir.join("frames.part"))?);
    writeln!(times, "{width} {height} {frequency}")?;
    let mut jpeg = Vec::new();
    for Sample {
        index,
        stamp,
        ready,
        copied,
        mut pixels,
    } in frames
    {
        // Mask the lower UI strip before any pixels leave process memory.
        let end = usize::from(height) * 9 / 10 * usize::from(width) * 3;
        pixels[end..].fill(0);
        jpeg.clear();
        Encoder::new(&mut jpeg, 82)
            .encode(&pixels, width, height, ColorType::Bgr)
            .map_err(io::Error::other)?;
        let _ = recycle.try_send(pixels);
        movie.write_all(&jpeg)?;
        writeln!(
            times,
            "{index} {stamp} {ready} {copied} {} {}",
            counter(),
            jpeg.len()
        )?;
    }
    movie.flush()?;
    times.flush()?;
    drop(times);
    fs::rename(dir.join("frames.part"), dir.join("frames.tsv"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_busy_encoder_skips_video_without_holding_the_game_buffer() {
        let (jobs, pending) = mpsc::sync_channel(1);
        let (release, free) = mpsc::sync_channel(1);
        release.try_send(vec![0; 3]).unwrap();
        let mut recording = Recording {
            free,
            jobs,
            index: 0,
        };
        let mut input = [1, 2, 3];
        recording.submit(41, &input);
        input.fill(9);
        recording.submit(42, &input);
        let first = pending.try_recv().unwrap();
        assert_eq!(first.pixels, [1, 2, 3]);
        assert_eq!(first.stamp, 41);
        assert!(pending.try_recv().is_err());
        release.try_send(first.pixels).unwrap();
        recording.submit(43, &input);
        let third = pending.try_recv().unwrap();
        assert_eq!((third.index, third.stamp), (3, 43));
        assert_eq!(third.pixels, input);
    }
}
