// Runs once in the page itself (added by app.py), because a listener made in a component iframe dies with that iframe.
(() => {
  // Streamlit Cloud shows the app in an iframe. The address bar and the Back button then belong to the outer page.
  let outer = null;
  try { if (parent !== window && parent.location.origin === location.origin) outer = parent; } catch { /* foreign page */ }
  const press = key => document.querySelector(`.st-key-${key} button`)?.click();
  const top = outer || window;

  // One history entry per page. The letters of one search share an entry, so that Back does not go through them.
  const searching = s => { const p = new URLSearchParams(s); return p.has('q') && !p.has('anime') && !p.has('page'); };
  const push = top.history.pushState.bind(top.history), replace = top.history.replaceState.bind(top.history);
  top.history.pushState = (state, title, url) => {
    const now = top.location.search, next = new URL(url, top.location.href).search;
    (now === next || (searching(now) && searching(next)) ? replace : push)(state, title, url);
  };
  if (outer) history.pushState = history.replaceState.bind(history);

  // Streamlit does not rerun on Back or Forward; a hidden button does that without a reload, so the draft is kept.
  top.addEventListener('popstate', () => {
    if (outer) history.replaceState(history.state, '', location.pathname + outer.location.search);
    setTimeout(press, 50, 'sync');
  });

  // Links with class "nav" change page in the running session. Ctrl or middle click still opens a new tab.
  let timer;
  const busy = on => {
    document.body.classList.toggle('busy', on);
    clearTimeout(timer);
    if (on) timer = setTimeout(busy, 8000, false);
    else document.querySelectorAll('.chosen').forEach(x => x.classList.remove('chosen'));
  };
  document.addEventListener('click', e => {
    if (e.target.closest('.st-key-nav_view, .st-key-nav_write, .st-key-link-back, .st-key-load_more')) busy(true);
    const a = e.target.closest('a.nav');
    if (!a || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    if (document.querySelector('.chosen')) return;          // second click of a double click
    const search = new URL(a.href).search;
    a.classList.add('chosen');
    busy(true);
    top.history.pushState({}, '', top.location.pathname + search);
    if (outer) history.replaceState({}, '', location.pathname + search);
    press('visit');
  }, true);

  // Search: a short pause in typing presses Enter for the user. Draft: kept in this tab only, so it survives a refresh.
  let typing;
  document.addEventListener('input', e => {
    if (e.target.closest('.st-key-editor')) sessionStorage.setItem('ani-draft', e.target.value);
    if (!e.target.closest('.st-key-q')) return;
    clearTimeout(typing);
    typing = setTimeout(() => ['keydown', 'keypress', 'keyup'].forEach(k => e.target.dispatchEvent(
      new KeyboardEvent(k, {key: 'Enter', code: 'Enter', keyCode: 13, charCode: 13, bubbles: true}))), 150);
  });

  // Synopsis: at most two hidden lines are shown right away, without Read more.
  const fit = () => document.querySelectorAll('details.syn:not([open])').forEach(d => {
    const p = d.querySelector('p');
    d.removeAttribute('data-fit');
    if (p.scrollHeight - p.clientHeight <= 2.2 * parseFloat(getComputedStyle(p).lineHeight)) d.setAttribute('data-fit', '');
  });
  new MutationObserver(fit).observe(document.body, {childList: true, subtree: true});
  addEventListener('resize', fit);
  document.fonts.ready.then(fit);
  fit();

  // The app has answered: stop the loading bar.
  new MutationObserver(() => {
    if (document.querySelector('.stApp')?.dataset.testScriptState !== 'running') busy(false);
  }).observe(document.querySelector('.stApp'), {attributes: true, attributeFilter: ['data-test-script-state']});
})();
