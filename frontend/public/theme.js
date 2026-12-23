// Apply the saved theme before the first paint, so a dark-mode user never sees a white flash.
// A file of its own, because the Content-Security-Policy allows no script inside the page (app/web.py).
try {
  document.documentElement.dataset.theme = localStorage.getItem('theme') === 'dark' ? 'dark' : 'light';
} catch {
  // no storage (private mode): light
}
