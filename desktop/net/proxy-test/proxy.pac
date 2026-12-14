function FindProxyForURL(url, host) {
  if (isPlainHostName(host) || dnsDomainIs(host, ".lan.test")) return "DIRECT";
  if (dnsDomainIs(host, ".corp.test") || shExpMatch(host, "*github*")) return "PROXY squid.corp.test:3128";
  return "DIRECT";
}
