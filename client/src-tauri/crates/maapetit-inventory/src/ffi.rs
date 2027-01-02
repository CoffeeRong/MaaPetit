//! In-process C ABI. A handle owns one private snapshot, never a file or lock.
//! Data crosses the ABI as UTF-8 JSON. Only this module deals with raw pointers.
use std::ffi::{c_char, CStr, CString};
use std::panic::{catch_unwind, AssertUnwindSafe};

use crate::balance::now_us;
use crate::snapshot::Snapshot;

/// The time that an operation is noted with. Also without a handle.
#[no_mangle]
extern "C" fn maapetit_inventory_now() -> u64 {
    now_us()
}

#[no_mangle]
extern "C" fn maapetit_inventory_new() -> *mut Snapshot {
    Box::into_raw(Box::new(Snapshot::default()))
}

/// The caller must exclusively own a live handle and pass a NUL-terminated
/// request for this call. A null result signals failure, never an empty stock.
#[no_mangle]
unsafe extern "C" fn maapetit_inventory_call(handle: *mut Snapshot, request: *const c_char) -> *mut c_char {
    if handle.is_null() || request.is_null() {
        return std::ptr::null_mut();
    }
    let result = catch_unwind(AssertUnwindSafe(|| {
        // SAFETY: the binding retains both objects and serializes access to the handle.
        let bytes = unsafe { CStr::from_ptr(request) }.to_bytes();
        let command = serde_json::from_slice(bytes).ok()?;
        let response = unsafe { &mut *handle }.run(command)?;
        CString::new(serde_json::to_vec(&response).ok()?).ok()
    }));
    result.ok().flatten().map_or(std::ptr::null_mut(), CString::into_raw)
}

/// SAFETY: consume exactly once the buffer allocated by maapetit_inventory_call.
#[no_mangle]
unsafe extern "C" fn maapetit_inventory_free(response: *mut c_char) {
    if !response.is_null() {
        drop(unsafe { CString::from_raw(response) });
    }
}

/// SAFETY: consume exactly once the handle allocated by maapetit_inventory_new.
#[no_mangle]
unsafe extern "C" fn maapetit_inventory_drop(handle: *mut Snapshot) {
    if !handle.is_null() {
        drop(unsafe { Box::from_raw(handle) });
    }
}
