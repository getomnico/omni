//! Proxy auto-config (PAC) scripts, evaluated with an embedded JavaScript engine.
//!
//! The engine isn't `Send`, so each script lives on its own thread and answers lookups over a
//! channel.

use std::net::{IpAddr, ToSocketAddrs, UdpSocket};
use std::sync::mpsc;
use std::thread;

use boa_engine::{
    Context, JsArgs, JsNativeError, JsResult, JsString, JsValue, NativeFunction, Source, js_string,
};
use tokio::sync::oneshot;

use crate::ProxyChoice;

/// The standard PAC helpers that need no host access, written in plain JavaScript. `dnsResolve`
/// and `myIpAddress` are native.
const HELPERS: &str = r#"
function isPlainHostName(host) { return host.indexOf('.') === -1; }
function dnsDomainIs(host, domain) {
  host = host.toLowerCase(); domain = domain.toLowerCase();
  return host.length >= domain.length && host.substring(host.length - domain.length) === domain;
}
function localHostOrDomainIs(host, hostdom) {
  host = host.toLowerCase(); hostdom = hostdom.toLowerCase();
  return host === hostdom || hostdom.lastIndexOf(host + '.', 0) === 0;
}
function isResolvable(host) { return dnsResolve(host) !== null; }
function __ipv4ToInt(ip) {
  var parts = String(ip).split('.');
  if (parts.length !== 4) return null;
  var n = 0;
  for (var i = 0; i < 4; i++) {
    if (!/^\d{1,3}$/.test(parts[i])) return null;
    var p = parseInt(parts[i], 10);
    if (p > 255) return null;
    n = n * 256 + p;
  }
  return n;
}
function isInNet(host, pattern, mask) {
  var ip = /^\d{1,3}(\.\d{1,3}){3}$/.test(host) ? host : dnsResolve(host);
  if (ip === null) return false;
  var a = __ipv4ToInt(ip), p = __ipv4ToInt(pattern), m = __ipv4ToInt(mask);
  if (a === null || p === null || m === null) return false;
  for (var bit = 31; bit >= 0; bit--) {
    var weight = Math.pow(2, bit);
    var mb = Math.floor(m / weight) % 2, ab = Math.floor(a / weight) % 2, pb = Math.floor(p / weight) % 2;
    if (mb === 1 && ab !== pb) return false;
  }
  return true;
}
function dnsDomainLevels(host) { return host.split('.').length - 1; }
function shExpMatch(str, shexp) {
  var re = '^' + String(shexp).replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.') + '$';
  return new RegExp(re).test(str);
}
function __inRange(value, low, high, wrap) {
  if (high === undefined) return value === low;
  if (low <= high) return value >= low && value <= high;
  return wrap && (value >= low || value <= high);
}
function weekdayRange(wd1, wd2, gmt) {
  var days = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
  if (wd2 === 'GMT') { gmt = wd2; wd2 = undefined; }
  var now = new Date();
  var today = gmt === 'GMT' ? now.getUTCDay() : now.getDay();
  var a = days.indexOf(wd1), b = wd2 === undefined ? undefined : days.indexOf(wd2);
  if (a === -1 || b === -1) return false;
  return __inRange(today, a, b, true);
}
function timeRange() {
  var args = Array.prototype.slice.call(arguments);
  var gmt = args[args.length - 1] === 'GMT';
  if (gmt) args.pop();
  var now = new Date();
  var h = gmt ? now.getUTCHours() : now.getHours();
  var m = gmt ? now.getUTCMinutes() : now.getMinutes();
  var s = gmt ? now.getUTCSeconds() : now.getSeconds();
  var t = h * 3600 + m * 60 + s;
  if (args.length === 1) return h === args[0];
  if (args.length === 2) return __inRange(h, args[0], args[1], true);
  if (args.length === 4) return __inRange(h * 60 + m, args[0] * 60 + args[1], args[2] * 60 + args[3], true);
  if (args.length === 6) return __inRange(t, args[0] * 3600 + args[1] * 60 + args[2], args[3] * 3600 + args[4] * 60 + args[5], true);
  return false;
}
function dateRange() {
  // Rarely used in practice; treated as always in range rather than guessed at.
  return true;
}
"#;

/// A compiled PAC script on its own thread.
pub struct PacScript {
    requests: mpsc::Sender<Lookup>,
}

struct Lookup {
    url: String,
    host: String,
    reply: oneshot::Sender<Result<String, String>>,
}

#[derive(Debug, thiserror::Error)]
pub enum PacError {
    #[error("PAC script didn't compile: {0}")]
    Compile(String),
    #[error("PAC script failed: {0}")]
    Eval(String),
    #[error("PAC thread stopped")]
    Stopped,
}

impl PacScript {
    pub fn compile(script: String) -> Result<PacScript, PacError> {
        let (requests, receiver) = mpsc::channel::<Lookup>();
        let (ready_tx, ready_rx) = mpsc::channel::<Result<(), String>>();
        thread::Builder::new()
            .name("pac".into())
            .spawn(move || {
                let mut context = match new_context(&script) {
                    Ok(context) => {
                        let _ = ready_tx.send(Ok(()));
                        context
                    }
                    Err(err) => {
                        let _ = ready_tx.send(Err(err));
                        return;
                    }
                };
                while let Ok(lookup) = receiver.recv() {
                    let result = find_proxy(&mut context, &lookup.url, &lookup.host);
                    let _ = lookup.reply.send(result);
                }
            })
            .map_err(|err| PacError::Compile(err.to_string()))?;
        match ready_rx.recv() {
            Ok(Ok(())) => Ok(PacScript { requests }),
            Ok(Err(err)) => Err(PacError::Compile(err)),
            Err(_) => Err(PacError::Stopped),
        }
    }

    /// Calls `FindProxyForURL` and returns its raw answer, such as `PROXY a:3128; DIRECT`.
    pub async fn find_proxy(&self, url: &str, host: &str) -> Result<String, PacError> {
        let (reply, answer) = oneshot::channel();
        self.requests
            .send(Lookup {
                url: url.to_owned(),
                host: host.to_owned(),
                reply,
            })
            .map_err(|_| PacError::Stopped)?;
        answer
            .await
            .map_err(|_| PacError::Stopped)?
            .map_err(PacError::Eval)
    }
}

fn new_context(script: &str) -> Result<Context, String> {
    let mut context = Context::default();
    // A broken or hostile script must not hang the app.
    context
        .runtime_limits_mut()
        .set_loop_iteration_limit(10_000_000);
    context.runtime_limits_mut().set_recursion_limit(1000);
    context
        .register_global_builtin_callable(
            js_string!("dnsResolve"),
            1,
            NativeFunction::from_fn_ptr(dns_resolve),
        )
        .map_err(|err| err.to_string())?;
    context
        .register_global_builtin_callable(
            js_string!("myIpAddress"),
            0,
            NativeFunction::from_fn_ptr(my_ip_address),
        )
        .map_err(|err| err.to_string())?;
    context
        .eval(Source::from_bytes(HELPERS))
        .map_err(|err| err.to_string())?;
    context
        .eval(Source::from_bytes(script))
        .map_err(|err| err.to_string())?;
    Ok(context)
}

fn find_proxy(context: &mut Context, url: &str, host: &str) -> Result<String, String> {
    let function = context
        .global_object()
        .get(js_string!("FindProxyForURL"), context)
        .map_err(|err| err.to_string())?;
    let Some(function) = function.as_callable() else {
        return Err("FindProxyForURL isn't defined".into());
    };
    let answer = function
        .call(
            &JsValue::undefined(),
            &[
                JsValue::from(JsString::from(url)),
                JsValue::from(JsString::from(host)),
            ],
            context,
        )
        .map_err(|err| err.to_string())?;
    match answer.as_string() {
        Some(text) => Ok(text.to_std_string_escaped()),
        None if answer.is_null_or_undefined() => Ok("DIRECT".into()),
        None => Err("FindProxyForURL didn't return a string".into()),
    }
}

fn dns_resolve(_: &JsValue, args: &[JsValue], context: &mut Context) -> JsResult<JsValue> {
    let host = args
        .get_or_undefined(0)
        .to_string(context)?
        .to_std_string_escaped();
    let resolved = (host.as_str(), 0)
        .to_socket_addrs()
        .ok()
        .and_then(|mut addrs| addrs.find(|addr| addr.is_ipv4()))
        .map(|addr| addr.ip().to_string());
    Ok(match resolved {
        Some(ip) => JsValue::from(JsString::from(ip.as_str())),
        None => JsValue::null(),
    })
}

fn my_ip_address(_: &JsValue, _: &[JsValue], _: &mut Context) -> JsResult<JsValue> {
    // The address of the interface that would carry traffic out, found without sending anything.
    let ip = UdpSocket::bind("0.0.0.0:0")
        .and_then(|socket| {
            socket.connect("198.51.100.1:80")?;
            socket.local_addr()
        })
        .map(|addr| addr.ip())
        .unwrap_or(IpAddr::from([127, 0, 0, 1]));
    if ip.is_unspecified() {
        return Err(JsNativeError::error()
            .with_message("no network address")
            .into());
    }
    Ok(JsValue::from(JsString::from(ip.to_string().as_str())))
}

/// Parses a PAC answer such as `PROXY a:3128; SOCKS5 b:1080; DIRECT`. Unknown entries are skipped.
pub fn parse_answer(answer: &str) -> Vec<ProxyChoice> {
    let mut choices = Vec::new();
    for entry in answer.split(';') {
        let mut words = entry.split_whitespace();
        let Some(kind) = words.next() else { continue };
        let target = words.next();
        match (kind.to_ascii_uppercase().as_str(), target) {
            ("DIRECT", _) => choices.push(ProxyChoice::Direct),
            ("PROXY" | "HTTP", Some(target)) => {
                if let Some(server) = crate::ProxyServer::parse(target, 80) {
                    choices.push(ProxyChoice::Http(server));
                }
            }
            ("HTTPS", Some(target)) => {
                if let Some(server) = crate::ProxyServer::parse(target, 443) {
                    choices.push(ProxyChoice::Https(server));
                }
            }
            ("SOCKS" | "SOCKS5" | "SOCKS4", Some(target)) => {
                if let Some(server) = crate::ProxyServer::parse(target, 1080) {
                    choices.push(ProxyChoice::Socks(server));
                }
            }
            _ => {}
        }
    }
    choices
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ProxyServer;

    const SCRIPT: &str = r#"
        function FindProxyForURL(url, host) {
            if (isPlainHostName(host) || dnsDomainIs(host, ".corp.example")) return "DIRECT";
            if (isInNet(host, "10.0.0.0", "255.0.0.0")) return "DIRECT";
            if (shExpMatch(host, "*.getomni.co")) return "PROXY squid.corp:3128; DIRECT";
            return "PROXY fallback:8080";
        }
    "#;

    #[tokio::test]
    async fn evaluates_standard_helpers() {
        let pac = PacScript::compile(SCRIPT.to_owned()).unwrap();
        assert_eq!(
            pac.find_proxy("https://intranet/", "intranet")
                .await
                .unwrap(),
            "DIRECT"
        );
        assert_eq!(
            pac.find_proxy("https://a.corp.example/", "a.corp.example")
                .await
                .unwrap(),
            "DIRECT"
        );
        assert_eq!(
            pac.find_proxy("https://10.2.3.4/", "10.2.3.4")
                .await
                .unwrap(),
            "DIRECT"
        );
        assert_eq!(
            pac.find_proxy("https://acme.getomni.co/", "acme.getomni.co")
                .await
                .unwrap(),
            "PROXY squid.corp:3128; DIRECT"
        );
        assert_eq!(
            pac.find_proxy("https://github.com/", "github.com")
                .await
                .unwrap(),
            "PROXY fallback:8080"
        );
    }

    #[test]
    fn rejects_broken_scripts() {
        assert!(PacScript::compile("function FindProxyForURL(".to_owned()).is_err());
    }

    #[tokio::test]
    async fn stops_runaway_scripts() {
        let pac = PacScript::compile("function FindProxyForURL(u, h) { for (;;) {} }".to_owned())
            .unwrap();
        assert!(pac.find_proxy("https://a/", "a").await.is_err());
    }

    #[test]
    fn parses_answers() {
        assert_eq!(
            parse_answer("PROXY a:3128; SOCKS5 b:1080;DIRECT ; bogus"),
            vec![
                ProxyChoice::Http(ProxyServer {
                    host: "a".into(),
                    port: 3128
                }),
                ProxyChoice::Socks(ProxyServer {
                    host: "b".into(),
                    port: 1080
                }),
                ProxyChoice::Direct,
            ]
        );
    }
}
