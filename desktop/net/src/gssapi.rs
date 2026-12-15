//! Kerberos through the system GSSAPI library, loaded at runtime so the app still starts on
//! machines without it. Uses the signed-in user's tickets (`kinit`, or the OS login on macOS).

use std::ffi::c_void;
use std::ptr;

use libloading::Library;

type OmUint32 = u32;

#[repr(C)]
struct GssBuffer {
    length: usize,
    value: *mut c_void,
}

// Apple's GSS framework packs OIDs to 2 bytes for binary compatibility with old releases.
#[cfg_attr(target_os = "macos", repr(C, packed(2)))]
#[cfg_attr(not(target_os = "macos"), repr(C))]
struct GssOid {
    length: OmUint32,
    elements: *const c_void,
}

const GSS_S_COMPLETE: OmUint32 = 0;
const GSS_S_CONTINUE_NEEDED: OmUint32 = 1;
const GSS_C_MUTUAL_FLAG: OmUint32 = 2;

/// 1.2.840.113554.1.2.1.4, a host-based service name such as `HTTP@proxy.corp`.
static NT_HOSTBASED_SERVICE: [u8; 10] =
    [0x2a, 0x86, 0x48, 0x86, 0xf7, 0x12, 0x01, 0x02, 0x01, 0x04];
/// 1.3.6.1.5.5.2, SPNEGO.
static SPNEGO: [u8; 6] = [0x2b, 0x06, 0x01, 0x05, 0x05, 0x02];

type ImportName = unsafe extern "C" fn(
    *mut OmUint32,
    *const GssBuffer,
    *const GssOid,
    *mut *mut c_void,
) -> OmUint32;
type InitSecContext = unsafe extern "C" fn(
    *mut OmUint32,
    *mut c_void,
    *mut *mut c_void,
    *mut c_void,
    *const GssOid,
    OmUint32,
    OmUint32,
    *mut c_void,
    *const GssBuffer,
    *mut *mut GssOid,
    *mut GssBuffer,
    *mut OmUint32,
    *mut OmUint32,
) -> OmUint32;
type ReleaseBuffer = unsafe extern "C" fn(*mut OmUint32, *mut GssBuffer) -> OmUint32;
type DeleteSecContext =
    unsafe extern "C" fn(*mut OmUint32, *mut *mut c_void, *mut GssBuffer) -> OmUint32;
type ReleaseName = unsafe extern "C" fn(*mut OmUint32, *mut *mut c_void) -> OmUint32;

#[cfg(target_os = "macos")]
const LIBRARIES: &[&str] = &["/System/Library/Frameworks/GSS.framework/GSS"];
#[cfg(not(target_os = "macos"))]
const LIBRARIES: &[&str] = &["libgssapi_krb5.so.2", "libgssapi.so.3", "libgssapi_krb5.so"];

pub struct GssContext {
    library: Library,
    name: *mut c_void,
    context: *mut c_void,
}

// The handles are only used from one task at a time.
unsafe impl Send for GssContext {}

impl GssContext {
    pub fn new(proxy_host: &str) -> Result<GssContext, String> {
        let library = LIBRARIES
            .iter()
            .find_map(|name| unsafe { Library::new(name) }.ok())
            .ok_or_else(|| "no GSSAPI library found".to_owned())?;
        let service = format!("HTTP@{proxy_host}");
        let buffer = GssBuffer {
            length: service.len(),
            value: service.as_ptr() as *mut c_void,
        };
        let oid = GssOid {
            length: NT_HOSTBASED_SERVICE.len() as OmUint32,
            elements: NT_HOSTBASED_SERVICE.as_ptr().cast(),
        };
        let mut name = ptr::null_mut();
        let mut minor = 0;
        let major = unsafe {
            let import: libloading::Symbol<ImportName> = library
                .get(b"gss_import_name\0")
                .map_err(|e| e.to_string())?;
            import(&mut minor, &buffer, &oid, &mut name)
        };
        if major != GSS_S_COMPLETE {
            return Err(format!("gss_import_name failed ({major:#x}/{minor})"));
        }
        Ok(GssContext {
            library,
            name,
            context: ptr::null_mut(),
        })
    }

    pub fn step(&mut self, input: &[u8]) -> Result<Vec<u8>, String> {
        let init: libloading::Symbol<InitSecContext> =
            unsafe { self.library.get(b"gss_init_sec_context\0") }.map_err(|e| e.to_string())?;
        let release: libloading::Symbol<ReleaseBuffer> =
            unsafe { self.library.get(b"gss_release_buffer\0") }.map_err(|e| e.to_string())?;
        let mech = GssOid {
            length: SPNEGO.len() as OmUint32,
            elements: SPNEGO.as_ptr().cast(),
        };
        let input_buffer = GssBuffer {
            length: input.len(),
            value: input.as_ptr() as *mut c_void,
        };
        let mut output = GssBuffer {
            length: 0,
            value: ptr::null_mut(),
        };
        let mut minor = 0;
        let major = unsafe {
            init(
                &mut minor,
                ptr::null_mut(),
                &mut self.context,
                self.name,
                &mech,
                GSS_C_MUTUAL_FLAG,
                0,
                ptr::null_mut(),
                if input.is_empty() {
                    ptr::null()
                } else {
                    &input_buffer
                },
                ptr::null_mut(),
                &mut output,
                ptr::null_mut(),
                ptr::null_mut(),
            )
        };
        let token = if output.value.is_null() {
            Vec::new()
        } else {
            unsafe { std::slice::from_raw_parts(output.value as *const u8, output.length) }.to_vec()
        };
        unsafe { release(&mut minor, &mut output) };
        if major != GSS_S_COMPLETE && major != GSS_S_CONTINUE_NEEDED {
            return Err(format!(
                "gss_init_sec_context failed ({major:#x}); is there a Kerberos ticket?"
            ));
        }
        Ok(token)
    }
}

impl Drop for GssContext {
    fn drop(&mut self) {
        let mut minor = 0;
        unsafe {
            if !self.context.is_null()
                && let Ok(delete) = self
                    .library
                    .get::<DeleteSecContext>(b"gss_delete_sec_context\0")
            {
                delete(&mut minor, &mut self.context, ptr::null_mut());
            }
            if !self.name.is_null()
                && let Ok(release) = self.library.get::<ReleaseName>(b"gss_release_name\0")
            {
                release(&mut minor, &mut self.name);
            }
        }
    }
}
