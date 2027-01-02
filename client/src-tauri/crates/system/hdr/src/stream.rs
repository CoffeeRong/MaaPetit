//! Demand-driven, single-reader transport. The host owns the request event.
//! The subscriber owns an exclusive reply event and a page-file mapping.
//! One request hands the image to the host until it signals the reply.
use super::controller_proxy::{CaptureState, DisplayState};
use crate::wgc_capture::StreamSize;
use std::io;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::sync::{mpsc, Arc, Mutex};
use std::thread::{self, JoinHandle};
use windows::{
    core::{GUID, HSTRING},
    Win32::{
        Foundation::{HANDLE, WAIT_ABANDONED_0, WAIT_OBJECT_0},
        System::{
            Memory::{
                MapViewOfFile, OpenFileMappingW, UnmapViewOfFile, FILE_MAP_WRITE,
                MEMORY_MAPPED_VIEW_ADDRESS,
            },
            Threading::{
                CreateEventW, OpenEventW, OpenMutexW, ReleaseMutex, SetEvent,
                WaitForMultipleObjects, EVENT_MODIFY_STATE, INFINITE, SYNCHRONIZATION_SYNCHRONIZE,
            },
        },
    },
};

fn own(handle: HANDLE) -> OwnedHandle {
    // SAFETY: only called with a newly created/opened kernel handle.
    unsafe { OwnedHandle::from_raw_handle(handle.0) }
}

fn raw(handle: &OwnedHandle) -> HANDLE {
    HANDLE(handle.as_raw_handle())
}

pub(super) enum Reply {
    Frame(i64),
    Quiet,
    Disconnected,
}

struct Snapshot {
    size: Option<(u32, u32)>,
    pixels: Vec<u8>,
}

struct Snapshots {
    tx: mpsc::Sender<Vec<u8>>,
    rx: mpsc::Receiver<Snapshot>,
    pixels: Vec<u8>,
}

/// A controller owns one WGC worker. Neither the D3D device nor a borrowed
/// MaaImageBuffer crosses threads. The ordinary API recycles its Vec by move.
pub(super) struct FrameServer {
    pub name: Option<String>,
    snapshot: Arc<OwnedHandle>,
    client: Mutex<Snapshots>,
    stop: Arc<OwnedHandle>,
    worker: Option<JoinHandle<()>>,
}

impl FrameServer {
    pub fn snapshot(&self, consume: impl FnOnce((u32, u32), &[u8]) -> bool) -> bool {
        let Ok(mut client) = self.client.lock() else {
            return false;
        };
        let pixels = std::mem::take(&mut client.pixels);
        if client.tx.send(pixels).is_err() || unsafe { SetEvent(raw(&self.snapshot)) }.is_err() {
            return false;
        }
        let Ok(Snapshot { size, pixels }) = client.rx.recv() else {
            return false;
        };
        client.pixels = pixels;
        size.is_some_and(|size| consume(size, &client.pixels))
    }

    pub fn start(status: Arc<DisplayState>, frame_pool: bool) -> io::Result<Self> {
        let name = format!("Local\\MaaPetitFrames-v4-{:032x}", GUID::new()?.to_u128());
        let stop = Arc::new(own(unsafe { CreateEventW(None, true, false, None)? }));
        let shutdown = stop.clone();
        let snapshot = Arc::new(own(unsafe { CreateEventW(None, false, false, None)? }));
        let local = snapshot.clone();
        let request = own(unsafe { CreateEventW(None, false, false, &HSTRING::from(&name))? });
        let ready = HSTRING::from(format!("{name}-ready"));
        let owner = HSTRING::from(format!("{name}-owner"));
        let image = HSTRING::from(format!("{name}-image"));
        let (tx, requests) = mpsc::channel();
        let (responses, rx) = mpsc::channel();
        let worker = thread::Builder::new()
            .name("wgc-capture".into())
            .spawn(move || {
                let mut capture = CaptureState::new(status, frame_pool);
                let mut subscriber: Option<Subscription> = None;
                loop {
                    let mut events = [
                        raw(&shutdown),
                        raw(&local),
                        raw(&request),
                        HANDLE::default(),
                    ];
                    let count = if let Some(sub) = &subscriber {
                        events[3] = raw(&sub.owner);
                        4
                    } else {
                        3
                    };
                    let event =
                        unsafe { WaitForMultipleObjects(&events[..count], false, INFINITE) };
                    if event.0 == WAIT_OBJECT_0.0 + 1 {
                        let Ok(mut buffer) = requests.try_recv() else {
                            break;
                        };
                        let size = capture.snapshot(&mut buffer);
                        if responses
                            .send(Snapshot {
                                size,
                                pixels: buffer,
                            })
                            .is_err()
                        {
                            break;
                        }
                    } else if frame_pool && event.0 == WAIT_OBJECT_0.0 + 2 {
                        if subscriber.is_none() {
                            let Ok(reply) =
                                (unsafe { OpenEventW(EVENT_MODIFY_STATE, false, &ready) })
                            else {
                                continue;
                            };
                            let reply = own(reply);
                            match Subscription::open(&owner, &image) {
                                Ok((owner, image)) => {
                                    subscriber = Some(Subscription {
                                        owner,
                                        image,
                                        reply,
                                    })
                                }
                                Err(err) => {
                                    log::warn!("Cannot attach frame subscriber: {err}");
                                    unsafe {
                                        let _ = SetEvent(raw(&reply));
                                    }
                                    continue;
                                }
                            }
                        }
                        if let Some(sub) = &mut subscriber {
                            sub.image
                                .respond(|size, after, buf| capture.next(size, after, buf));
                            unsafe {
                                let _ = SetEvent(raw(&sub.reply));
                            }
                        }
                    } else if event.0 == WAIT_OBJECT_0.0 + 3 || event.0 == WAIT_ABANDONED_0.0 + 3 {
                        // The reader left its context or its thread died. Release the
                        // image before acknowledging so a new size is safe immediately.
                        if let Some(Subscription {
                            image,
                            owner,
                            reply,
                        }) = subscriber.take()
                        {
                            drop(image);
                            unsafe {
                                let _ = ReleaseMutex(raw(&owner));
                            }
                            drop(owner);
                            unsafe {
                                let _ = SetEvent(raw(&reply));
                            }
                        }
                    } else {
                        break;
                    }
                }
            })?;
        Ok(Self {
            name: frame_pool.then_some(name),
            snapshot,
            client: Mutex::new(Snapshots {
                tx,
                rx,
                pixels: Vec::new(),
            }),
            stop,
            worker: Some(worker),
        })
    }
}

impl Drop for FrameServer {
    fn drop(&mut self) {
        unsafe {
            let _ = SetEvent(raw(&self.stop));
        }
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

// Little-endian <IIIIqqQ>: source/target, after, reply, mapping id.
// Only reply is host-written:
// positive QPC timestamp (100 ns), zero for a quiet window, negative on failure.
const HEADER: usize = 40;
struct View(MEMORY_MAPPED_VIEW_ADDRESS);
impl View {
    fn map(file: &OwnedHandle, bytes: usize) -> io::Result<Self> {
        let view = unsafe { MapViewOfFile(raw(file), FILE_MAP_WRITE, 0, 0, bytes) };
        if view.Value.is_null() {
            return Err(io::Error::last_os_error());
        }
        Ok(Self(view))
    }
}
impl Drop for View {
    fn drop(&mut self) {
        unsafe {
            let _ = UnmapViewOfFile(self.0);
        }
    }
}

struct Subscription {
    owner: OwnedHandle,
    image: SharedImage,
    reply: OwnedHandle,
}

impl Subscription {
    fn open(owner: &HSTRING, image: &HSTRING) -> io::Result<(OwnedHandle, SharedImage)> {
        let owner = own(unsafe { OpenMutexW(SYNCHRONIZATION_SYNCHRONIZE, false, owner)? });
        Ok((owner, SharedImage::open(image)?))
    }
}

struct SharedImage {
    #[cfg(feature = "profile-frames")]
    recording: Option<super::recording::Recording>,
    header: View,
    view: View,
    size: StreamSize,
    bytes: usize,
}

impl SharedImage {
    fn open(name: &HSTRING) -> io::Result<Self> {
        let file = own(unsafe { OpenFileMappingW(FILE_MAP_WRITE.0, false, name)? });
        let header = View::map(&file, HEADER)?;
        // SAFETY: MapViewOfFile guarantees at least HEADER bytes. Copy the
        // untrusted header exactly once and never borrow shared bytes as a slice.
        let data = unsafe { header.0.Value.cast::<[u8; HEADER]>().read_volatile() };
        let word = |i: usize| u32::from_le_bytes(data[i..i + 4].try_into().unwrap());
        let (w, h) = (word(8), word(12));
        if w == 0 || h == 0 || w > 8192 || h > 8192 {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let size = StreamSize {
            source: (word(0), word(4)),
            target: (w, h),
        };
        let bytes = (w * h * 3) as usize;
        // Frames can outlive their subscription in the reader. Never reuse
        // its image mapping after reconnect, even at the same resolution.
        let id = u64::from_le_bytes(data[32..40].try_into().unwrap());
        let images = HSTRING::from(format!("{name}-{id:016x}"));
        let pixels = own(unsafe { OpenFileMappingW(FILE_MAP_WRITE.0, false, &images)? });
        let view = View::map(&pixels, bytes)?;
        Ok(Self {
            #[cfg(feature = "profile-frames")]
            recording: super::recording::Recording::start(id, size.target),
            header,
            view,
            size,
            bytes,
        })
    }
    fn respond(&mut self, read: impl FnOnce(StreamSize, i64, &mut [u8]) -> Reply) {
        let words = self.header.0.Value.cast::<i64>();
        // SAFETY: the aligned header is mapped for the subscription lifetime.
        // Only the watermark can change after the dimensions are validated.
        let after = unsafe { words.add(2).read_volatile() };
        // The request transfers exclusive write access until we signal ready.
        let pixels =
            unsafe { std::slice::from_raw_parts_mut(self.view.0.Value.cast::<u8>(), self.bytes) };
        let stamp = match read(self.size, after, pixels) {
            Reply::Frame(t) if t > after => {
                #[cfg(feature = "profile-frames")]
                if let Some(recorder) = &mut self.recording {
                    recorder.submit(t, pixels);
                }
                t
            }
            Reply::Quiet => 0,
            _ => -1,
        };
        // SAFETY: the view starts on a page boundary and the reply word is aligned.
        unsafe {
            words.add(3).write_volatile(stamp);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::Win32::{
        Foundation::INVALID_HANDLE_VALUE,
        System::Memory::{CreateFileMappingW, PAGE_READWRITE},
    };

    #[test]
    fn shared_image_is_published_only_for_complete_new_frames() -> io::Result<()> {
        let name = HSTRING::from(format!(
            "Local\\stream-test-{:032x}",
            GUID::new()?.to_u128()
        ));
        let file = own(unsafe {
            CreateFileMappingW(
                INVALID_HANDLE_VALUE,
                None,
                PAGE_READWRITE,
                0,
                HEADER as u32,
                &name,
            )?
        });
        let view = View::map(&file, HEADER)?;
        // SAFETY: this test owns the mapping. The host runs synchronously.
        let words = view.0.Value.cast::<i64>();
        unsafe {
            words.write(3840 | 2160 << 32);
            words.add(1).write(3 | 2 << 32);
            words.add(2).write(7);
        }
        let images = HSTRING::from(format!("{name}-0000000000000000"));
        let data = own(unsafe {
            CreateFileMappingW(INVALID_HANDLE_VALUE, None, PAGE_READWRITE, 0, 18, &images)?
        });
        let pixels = View::map(&data, 18)?;
        let mut image = SharedImage::open(&name)?;
        for (reply, expected) in [
            (Reply::Frame(8), 8),
            (Reply::Frame(7), -1),
            (Reply::Quiet, 0),
            (Reply::Disconnected, -1),
        ] {
            let mut reply = Some(reply);
            image.respond(|size, after, buf| {
                assert_eq!(size.source, (3840, 2160));
                assert_eq!(size.target, (3, 2));
                assert_eq!(after, 7);
                assert_eq!(buf.len(), 18);
                if expected > 0 {
                    buf.fill(expected as u8);
                }
                reply.take().unwrap()
            });
            unsafe {
                assert_eq!(words.add(3).read(), expected);
                assert_eq!(pixels.0.Value.cast::<[u8; 18]>().read(), [8; 18]);
            }
        }
        // Only the watermark changes after attach. Re-reading dimensions
        // supplied by a client could otherwise overrun the retained view.
        unsafe {
            words.add(1).write(1024 | 1024 << 32);
            words.add(2).write(42);
        }
        image.respond(|size, after, buf| {
            assert_eq!(size.target, (3, 2));
            assert_eq!(after, 42);
            buf.fill(9);
            Reply::Frame(43)
        });
        unsafe {
            assert_eq!(words.add(3).read(), 43);
            assert_eq!(pixels.0.Value.cast::<[u8; 18]>().read(), [9; 18]);
        }
        for target in [0, 8193 | 1 << 32, 1024 | 1024 << 32] {
            unsafe { words.add(1).write(target) };
            assert!(SharedImage::open(&name).is_err());
        }
        Ok(())
    }
}
