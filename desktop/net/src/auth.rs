//! Proxy sign-in: Negotiate (Kerberos), NTLM and Basic, answering `407` challenges.
//!
//! NTLM and Negotiate authenticate the connection, not the request, so every round of a session
//! must go over the same connection. The bridge takes care of that.

use base64::Engine;
use base64::engine::general_purpose::STANDARD as BASE64;
use sspi::{
    AuthIdentity, BufferType, ClientRequestFlags, CredentialUse, DataRepresentation, Ntlm,
    SecurityBuffer, SecurityStatus, Sspi, SspiImpl, Username,
};

use crate::ProxyCredentials;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Challenge {
    /// Lowercase scheme name, such as `negotiate`, `ntlm` or `basic`.
    pub scheme: String,
    /// The rest of the header: a base64 token for NTLM and Negotiate, `realm=...` for Basic.
    pub param: Option<String>,
}

/// Parses `Proxy-Authenticate` header values. Each value names one scheme; proxies send one
/// header per scheme.
pub fn parse_challenges<'a>(values: impl IntoIterator<Item = &'a str>) -> Vec<Challenge> {
    values
        .into_iter()
        .filter_map(|value| {
            let value = value.trim();
            let (scheme, param) = match value.split_once(char::is_whitespace) {
                Some((scheme, param)) => (
                    scheme,
                    Some(param.trim().to_owned()).filter(|p| !p.is_empty()),
                ),
                None => (value, None),
            };
            (!scheme.is_empty()).then(|| Challenge {
                scheme: scheme.to_ascii_lowercase(),
                param,
            })
        })
        .collect()
}

#[derive(Debug, thiserror::Error)]
pub enum AuthError {
    #[error("the proxy needs a sign-in the app can't do (offered: {0})")]
    Unsupported(String),
    #[error("the proxy needs a user name and password")]
    NeedsCredentials,
    #[error("the proxy refused the sign-in ({0})")]
    Rejected(&'static str),
    #[error("{scheme} sign-in failed: {message}")]
    Failed {
        scheme: &'static str,
        message: String,
    },
}

/// One sign-in attempt on one connection.
pub enum AuthSession {
    Basic,
    Ntlm(NtlmSession),
    Negotiate(NegotiateSession),
}

impl AuthSession {
    /// The lowercase scheme name, as in a challenge.
    pub fn key(&self) -> &'static str {
        match self {
            AuthSession::Basic => "basic",
            AuthSession::Ntlm(_) => "ntlm",
            AuthSession::Negotiate(_) => "negotiate",
        }
    }

    pub fn scheme(&self) -> &'static str {
        match self {
            AuthSession::Basic => "Basic",
            AuthSession::Ntlm(_) => "NTLM",
            AuthSession::Negotiate(_) => "Negotiate",
        }
    }

    /// Picks a scheme the proxy offers and returns the first `Proxy-Authorization` value.
    /// Prefers Negotiate, then NTLM, then Basic, as browsers do.
    /// Schemes in `skip` already failed on this proxy and aren't tried again.
    pub fn start(
        proxy_host: &str,
        challenges: &[Challenge],
        credentials: Option<&ProxyCredentials>,
        skip: &[&str],
    ) -> Result<(AuthSession, String), AuthError> {
        let offered =
            |scheme: &str| !skip.contains(&scheme) && challenges.iter().any(|c| c.scheme == scheme);
        let mut last_error = None;
        if offered("negotiate") {
            match NegotiateSession::start(proxy_host) {
                Ok((session, token)) => {
                    return Ok((
                        AuthSession::Negotiate(session),
                        format!("Negotiate {token}"),
                    ));
                }
                Err(err) => {
                    tracing::info!("Negotiate unavailable: {err}");
                    last_error = Some(err);
                }
            }
        }
        if offered("ntlm") {
            match NtlmSession::start(proxy_host, credentials) {
                Ok((session, token)) => {
                    return Ok((AuthSession::Ntlm(session), format!("NTLM {token}")));
                }
                Err(err) => {
                    tracing::info!("NTLM unavailable: {err}");
                    last_error = Some(err);
                }
            }
        }
        if offered("basic") {
            let Some(credentials) = credentials else {
                return Err(AuthError::NeedsCredentials);
            };
            let raw = format!("{}:{}", credentials.username, credentials.password);
            return Ok((AuthSession::Basic, format!("Basic {}", BASE64.encode(raw))));
        }
        Err(last_error.unwrap_or_else(|| {
            AuthError::Unsupported(
                challenges
                    .iter()
                    .map(|c| c.scheme.as_str())
                    .collect::<Vec<_>>()
                    .join(", "),
            )
        }))
    }

    /// Answers the proxy's next `407` in the same session.
    pub fn next(&mut self, challenges: &[Challenge]) -> Result<String, AuthError> {
        match self {
            AuthSession::Basic => Err(AuthError::Rejected("Basic")),
            AuthSession::Ntlm(session) => {
                let token = token_for(challenges, "ntlm").ok_or(AuthError::Rejected("NTLM"))?;
                Ok(format!("NTLM {}", session.step(&token)?))
            }
            AuthSession::Negotiate(session) => {
                let token =
                    token_for(challenges, "negotiate").ok_or(AuthError::Rejected("Negotiate"))?;
                Ok(format!("Negotiate {}", session.step(&token)?))
            }
        }
    }
}

fn token_for(challenges: &[Challenge], scheme: &str) -> Option<Vec<u8>> {
    let param = challenges
        .iter()
        .find(|c| c.scheme == scheme)?
        .param
        .as_deref()?;
    BASE64.decode(param.trim()).ok()
}

/// NTLM with a user name and password, done in-process. On Windows, the signed-in user's
/// credentials are used through the OS instead, so no password is needed.
pub struct NtlmSession {
    inner: NtlmInner,
    target: String,
}

enum NtlmInner {
    Explicit {
        ntlm: Box<Ntlm>,
        handle: <Ntlm as SspiImpl>::CredentialsHandle,
    },
    #[cfg(windows)]
    Native(crate::winsspi::SspiContext),
}

impl NtlmSession {
    fn start(
        proxy_host: &str,
        credentials: Option<&ProxyCredentials>,
    ) -> Result<(NtlmSession, String), AuthError> {
        let target = format!("HTTP/{proxy_host}");
        let inner = match credentials {
            Some(credentials) => {
                let mut ntlm = Box::new(Ntlm::new());
                let identity = AuthIdentity {
                    username: parse_username(&credentials.username)?,
                    password: credentials.password.clone().into(),
                };
                let acquired = ntlm
                    .acquire_credentials_handle()
                    .with_credential_use(CredentialUse::Outbound)
                    .with_auth_data(&identity)
                    .execute(&mut *ntlm)
                    .map_err(|e| failed("NTLM", e))?;
                NtlmInner::Explicit {
                    ntlm,
                    handle: acquired.credentials_handle,
                }
            }
            #[cfg(windows)]
            None => NtlmInner::Native(
                crate::winsspi::SspiContext::new("NTLM", &target).map_err(|e| failed("NTLM", e))?,
            ),
            #[cfg(not(windows))]
            None => return Err(AuthError::NeedsCredentials),
        };
        let mut session = NtlmSession { inner, target };
        let token = session.step(&[])?;
        Ok((session, token))
    }

    fn step(&mut self, input: &[u8]) -> Result<String, AuthError> {
        let output = match &mut self.inner {
            NtlmInner::Explicit { ntlm, handle } => {
                let mut input_buffer = vec![SecurityBuffer::new(input.to_vec(), BufferType::Token)];
                let mut output_buffer = vec![SecurityBuffer::new(Vec::new(), BufferType::Token)];
                let mut builder = ntlm
                    .initialize_security_context()
                    .with_credentials_handle(handle)
                    .with_context_requirements(ClientRequestFlags::ALLOCATE_MEMORY)
                    .with_target_data_representation(DataRepresentation::Native)
                    .with_target_name(&self.target)
                    .with_output(&mut output_buffer);
                if !input.is_empty() {
                    builder = builder.with_input(&mut input_buffer);
                }
                let result = ntlm
                    .initialize_security_context_impl(&mut builder)
                    .map_err(|e| failed("NTLM", e))?
                    .resolve_to_result()
                    .map_err(|e| failed("NTLM", e))?;
                if matches!(
                    result.status,
                    SecurityStatus::CompleteAndContinue | SecurityStatus::CompleteNeeded
                ) {
                    ntlm.complete_auth_token(&mut output_buffer)
                        .map_err(|e| failed("NTLM", e))?;
                }
                std::mem::take(&mut output_buffer[0].buffer)
            }
            #[cfg(windows)]
            NtlmInner::Native(context) => context.step(input).map_err(|e| failed("NTLM", e))?,
        };
        Ok(BASE64.encode(output))
    }
}

fn parse_username(username: &str) -> Result<Username, AuthError> {
    let parsed = match username.split_once('\\') {
        Some((domain, user)) => Username::new(user, Some(domain)),
        None => Username::parse(username),
    };
    parsed.map_err(|e| failed("NTLM", e))
}

/// Negotiate (SPNEGO, usually Kerberos) with the signed-in user's tickets: GSSAPI on macOS and
/// Linux, SSPI on Windows. Needs no password.
pub struct NegotiateSession {
    #[cfg(unix)]
    context: crate::gssapi::GssContext,
    #[cfg(windows)]
    context: crate::winsspi::SspiContext,
}

impl NegotiateSession {
    fn start(proxy_host: &str) -> Result<(NegotiateSession, String), AuthError> {
        #[cfg(unix)]
        let context =
            crate::gssapi::GssContext::new(proxy_host).map_err(|e| failed("Negotiate", e))?;
        #[cfg(windows)]
        let context = crate::winsspi::SspiContext::new("Negotiate", &format!("HTTP/{proxy_host}"))
            .map_err(|e| failed("Negotiate", e))?;
        let mut session = NegotiateSession { context };
        let token = session.step(&[])?;
        Ok((session, token))
    }

    fn step(&mut self, input: &[u8]) -> Result<String, AuthError> {
        let output = self
            .context
            .step(input)
            .map_err(|e| failed("Negotiate", e))?;
        Ok(BASE64.encode(output))
    }
}

fn failed(scheme: &'static str, err: impl std::fmt::Display) -> AuthError {
    AuthError::Failed {
        scheme,
        message: err.to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_challenges() {
        let challenges =
            parse_challenges(["Negotiate", "NTLM TlRMTVNTUAACAAAA", "Basic realm=\"corp\""]);
        assert_eq!(challenges.len(), 3);
        assert_eq!(
            challenges[0],
            Challenge {
                scheme: "negotiate".into(),
                param: None
            }
        );
        assert_eq!(challenges[1].param.as_deref(), Some("TlRMTVNTUAACAAAA"));
        assert_eq!(challenges[2].scheme, "basic");
    }

    #[test]
    fn basic_needs_credentials() {
        let challenges = parse_challenges(["Basic realm=\"corp\""]);
        assert!(matches!(
            AuthSession::start("proxy", &challenges, None, &[]),
            Err(AuthError::NeedsCredentials)
        ));
        let credentials = ProxyCredentials {
            username: "alice".into(),
            password: "secret".into(),
        };
        let (session, header) =
            AuthSession::start("proxy", &challenges, Some(&credentials), &[]).unwrap();
        assert_eq!(session.scheme(), "Basic");
        assert_eq!(header, format!("Basic {}", BASE64.encode("alice:secret")));
    }

    #[test]
    fn ntlm_starts_with_a_negotiate_message() {
        let challenges = parse_challenges(["NTLM"]);
        let credentials = ProxyCredentials {
            username: "CORP\\alice".into(),
            password: "secret".into(),
        };
        let (session, header) =
            AuthSession::start("proxy", &challenges, Some(&credentials), &[]).unwrap();
        assert_eq!(session.scheme(), "NTLM");
        let token = BASE64
            .decode(header.strip_prefix("NTLM ").unwrap())
            .unwrap();
        assert!(token.starts_with(b"NTLMSSP\0\x01\0\0\0"));
    }
}
