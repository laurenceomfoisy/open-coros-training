// Coros Teams web app XHR sniffer.
//
// Paste this in DevTools console at https://t.coros.com/admin/views/schedule
// AFTER logging in. Every XHR request will be captured into window._netXHR
// with the request body, status, and (truncated) response.
//
// Then perform UI actions you want to reverse engineer (click +, fill modal,
// click Save, drag-and-drop, delete, etc.). Inspect captures with:
//
//   window._netXHR.filter(n => n.url.includes('/schedule/update')).slice(-1)
//
// Tip: replay any captured POST via the page's axios instance to keep
// CSRF/cookies/headers handled for you:
//
//   const ax = document.querySelector('#app').__vue_app__.config.globalProperties.$axios;
//   await ax.post('/training/schedule/update', JSON.parse(captured.reqBody));

(() => {
  window._netXHR = [];
  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;

  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this._url = url;
    this._method = method;
    return origOpen.call(this, method, url, ...rest);
  };

  XMLHttpRequest.prototype.send = function (body) {
    const captured = body == null ? null : (typeof body === 'string' ? body : String(body));
    const slot = {
      url: this._url,
      method: this._method,
      reqBody: captured,   // IMPORTANT: capture body BEFORE addEventListener closure runs
      status: null,
      resp: null,
    };
    window._netXHR.push(slot);
    this.addEventListener('load', () => {
      slot.status = this.status;
      slot.resp = (this.responseText || '').substring(0, 2000);
    });
    return origSend.call(this, body);
  };

  console.log('[coros-sniffer] armed. perform UI actions, then inspect window._netXHR');
  return 'armed';
})();
