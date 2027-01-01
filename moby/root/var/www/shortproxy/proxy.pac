// Proxy auto-configuration for shortproxy.home (homelab/moby). Point a
// browser or a Wi-Fi network's proxy setting at
// https://shortproxy.home/proxy.pac to take Shorts out of YouTube.
//
// Only the three names YouTube serves its pages and page data from go through
// the proxy. Video streams (googlevideo.com), images and every other site go
// direct, untouched and undecrypted. There is no DIRECT fallback on the proxy
// line on purpose: if the proxy is down YouTube fails, rather than Shorts
// quietly coming back.
function FindProxyForURL(url, host) {
  host = host.toLowerCase();
  if (host === "youtube.com" || host === "www.youtube.com" || host === "m.youtube.com") {
    return "PROXY shortproxy.home:3128";
  }
  return "DIRECT";
}
