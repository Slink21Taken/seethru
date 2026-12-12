// Dark is the default, always. Light is an opt-in stored by the top-bar toggle.
// Loaded synchronously from <head> so it runs before first paint (no flash).
// External file (not inline) so the production CSP can use script-src 'self'.
try {
  var t = localStorage.getItem('sentinel-theme')
  document.documentElement.setAttribute('data-theme', t === 'light' ? 'light' : 'dark')
  if (t === 'light') document.querySelector('meta[name="theme-color"]').setAttribute('content', '#f5f4fb')
} catch {
  // storage unavailable (private mode / blocked): keep the default dark theme
}
