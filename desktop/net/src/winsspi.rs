//! Windows SSPI with the signed-in user's credentials, for NTLM and Negotiate proxy sign-in.

use std::ptr;

use windows_sys::Win32::Foundation::{
    SEC_E_OK, SEC_I_COMPLETE_AND_CONTINUE, SEC_I_COMPLETE_NEEDED, SEC_I_CONTINUE_NEEDED,
};
use windows_sys::Win32::Security::Authentication::Identity::{
    AcquireCredentialsHandleW, CompleteAuthToken, DeleteSecurityContext, FreeContextBuffer,
    FreeCredentialsHandle, ISC_REQ_ALLOCATE_MEMORY, ISC_REQ_CONNECTION, InitializeSecurityContextW,
    SECBUFFER_TOKEN, SECBUFFER_VERSION, SECPKG_CRED_OUTBOUND, SECURITY_NATIVE_DREP, SecBuffer,
    SecBufferDesc,
};
use windows_sys::Win32::Security::Credentials::SecHandle;

pub struct SspiContext {
    credentials: SecHandle,
    context: Option<SecHandle>,
    target: Vec<u16>,
}

unsafe impl Send for SspiContext {}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

impl SspiContext {
    pub fn new(package: &str, target: &str) -> Result<SspiContext, String> {
        let package = wide(package);
        let mut credentials = SecHandle {
            dwLower: 0,
            dwUpper: 0,
        };
        let mut expiry = 0i64;
        let status = unsafe {
            AcquireCredentialsHandleW(
                ptr::null(),
                package.as_ptr(),
                SECPKG_CRED_OUTBOUND,
                ptr::null(),
                ptr::null(),
                None,
                ptr::null(),
                &mut credentials,
                &mut expiry,
            )
        };
        if status != SEC_E_OK {
            return Err(format!("AcquireCredentialsHandle failed ({status:#x})"));
        }
        Ok(SspiContext {
            credentials,
            context: None,
            target: wide(target),
        })
    }

    pub fn step(&mut self, input: &[u8]) -> Result<Vec<u8>, String> {
        let mut input_buffer = SecBuffer {
            cbBuffer: input.len() as u32,
            BufferType: SECBUFFER_TOKEN,
            pvBuffer: input.as_ptr() as *mut _,
        };
        let input_desc = SecBufferDesc {
            ulVersion: SECBUFFER_VERSION,
            cBuffers: 1,
            pBuffers: &mut input_buffer,
        };
        let mut output_buffer = SecBuffer {
            cbBuffer: 0,
            BufferType: SECBUFFER_TOKEN,
            pvBuffer: ptr::null_mut(),
        };
        let mut output_desc = SecBufferDesc {
            ulVersion: SECBUFFER_VERSION,
            cBuffers: 1,
            pBuffers: &mut output_buffer,
        };
        let mut new_context = SecHandle {
            dwLower: 0,
            dwUpper: 0,
        };
        let mut attributes = 0u32;
        let mut expiry = 0i64;
        let existing = self
            .context
            .as_ref()
            .map_or(ptr::null(), |c| c as *const SecHandle);
        let status = unsafe {
            InitializeSecurityContextW(
                &self.credentials,
                existing,
                self.target.as_ptr(),
                ISC_REQ_ALLOCATE_MEMORY | ISC_REQ_CONNECTION,
                0,
                SECURITY_NATIVE_DREP,
                if input.is_empty() {
                    ptr::null()
                } else {
                    &input_desc
                },
                0,
                &mut new_context,
                &mut output_desc,
                &mut attributes,
                &mut expiry,
            )
        };
        if self.context.is_none() {
            self.context = Some(new_context);
        }
        if status == SEC_I_COMPLETE_NEEDED || status == SEC_I_COMPLETE_AND_CONTINUE {
            if let Some(context) = &self.context {
                unsafe { CompleteAuthToken(context, &output_desc) };
            }
        }
        let token = if output_buffer.pvBuffer.is_null() {
            Vec::new()
        } else {
            let token = unsafe {
                std::slice::from_raw_parts(
                    output_buffer.pvBuffer as *const u8,
                    output_buffer.cbBuffer as usize,
                )
            }
            .to_vec();
            unsafe { FreeContextBuffer(output_buffer.pvBuffer) };
            token
        };
        if status != SEC_E_OK
            && status != SEC_I_CONTINUE_NEEDED
            && status != SEC_I_COMPLETE_NEEDED
            && status != SEC_I_COMPLETE_AND_CONTINUE
        {
            return Err(format!("InitializeSecurityContext failed ({status:#x})"));
        }
        Ok(token)
    }
}

impl Drop for SspiContext {
    fn drop(&mut self) {
        unsafe {
            if let Some(context) = &self.context {
                DeleteSecurityContext(context);
            }
            FreeCredentialsHandle(&self.credentials);
        }
    }
}
