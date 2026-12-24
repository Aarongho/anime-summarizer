// Runs once in the page itself (added by ui.py), because a listener made in a component iframe dies with that iframe.
(() => {
  // Streamlit Cloud shows the app in an iframe. The address bar and the Back button then belong to the outer page.
  let outer = null;
  try { if (parent !== window && parent.location.origin === location.origin) outer = parent; } catch { /* foreign page */ }
  let retry;
  const press = (name, tries = 100) => {                    // the button is missing for a moment while the page is redrawn
    clearTimeout(retry);
    const button = document.querySelector(`.stApp .st-key-${name} button`);
    if (button) button.click(); else if (tries) retry = setTimeout(press, 30, name, tries - 1);
  };
  const top = outer || window;

  // One history entry per page. The letters of one search share an entry, so that Back does not go through them.
  // An answer to a search that arrives after another page was chosen must not change the address back.
  const late = search => pending !== null && key(search) !== key(pending.search);
  const searching = s => { const p = new URLSearchParams(s); return p.has('q') && !p.has('anime') && !p.has('page'); };
  const push = top.history.pushState.bind(top.history), replace = top.history.replaceState.bind(top.history);
  top.history.pushState = (state, title, url) => {
    const now = top.location.search, next = new URL(url, top.location.href).search;
    if (late(next)) return;
    (now === next || (searching(now) && searching(next)) ? replace : push)(state, title, url);
  };
  if (outer) {
    const set = history.replaceState.bind(history);
    history.pushState = (state, title, url) => { if (!late(new URL(url, location.href).search)) set(state, title, url); };
  }

  // Streamlit does not rerun on Back or Forward; a hidden button does that without a reload, so the draft is kept.
  top.addEventListener('popstate', () => {
    if (outer) history.replaceState(history.state, '', location.pathname + outer.location.search);
    busy(true);
    leave(top.location.search, {keepPlace: true});
    setTimeout(press, 0, 'sync');
  });

  // Instant pages. The server needs about half a second for every click, so until it answers a copy is shown on top of the
  // page: the page itself when it was open before, otherwise a sketch with the poster and title of the chosen card.
  const $ = selector => document.querySelector(selector);
  const key = search => { const p = new URLSearchParams(search); p.sort(); return p.toString(); };
  const isList = search => { const p = new URLSearchParams(search); return !p.has('anime') && !p.has('page'); };
  const listOf = search => { const p = new URLSearchParams(search); p.delete('anime'); p.delete('page'); return '?' + p; };
  const main = () => $('.stApp [data-testid="stMain"]');
  const saved = new Map();                                  // address -> {page, scroll}
  let shownSearch = top.location.search, pending = null, timer, typing;

  const copyOf = () => {
    const page = main().querySelector('[data-testid="stMainBlockContainer"]').cloneNode(true);
    page.querySelectorAll('iframe, script, .st-key-hidden').forEach(x => x.remove());
    page.querySelectorAll('.chosen').forEach(x => x.classList.remove('chosen'));
    page.removeAttribute('data-testid');
    return page;
  };
  const remember = () => {                                  // the page that is being left
    if (pending || new URLSearchParams(shownSearch).has('page')) return;
    saved.delete(key(shownSearch));
    saved.set(key(shownSearch), {page: copyOf(), scroll: main().scrollTop});
    if (saved.size > 20) saved.delete(saved.keys().next().value);
  };
  const sketch = card => {                                  // without a card: the review page
    const page = copyOf(), body = document.createElement('div');
    let bar = page.querySelector('.st-key-navbar');
    while (bar.parentElement.children.length < 3) bar = bar.parentElement;   // the element next to the rest of the page
    while (bar.nextSibling) bar.nextSibling.remove();
    if (card) {
      body.innerHTML = '<div class="ghost-back"><span class="ic ic-back"></span> Back to all anime</div><div class="hero"><img alt=""><div class="head"><h1></h1><div class="ghost short"></div></div>'
        + '<div class="about"><div class="ghost tall"></div></div><div class="foot"><span>&nbsp;</span></div></div><div class="ghost wide"></div><div class="ghost-cards">' + '<div class="ghost"></div>'.repeat(3) + '</div>';
      body.querySelector('h1').textContent = card.querySelector('.title').textContent;
      body.querySelector('img').src = card.querySelector('img')?.src || '';
    } else {
      body.innerHTML = '<div class="intro"><h1>Try your own review</h1><p>&nbsp;</p></div><div class="ghost short"></div><div class="ghost area"></div>';
      const [a, b] = ['view', 'write'].map(k => page.querySelector(`.st-key-nav_${k} button`));
      [a.className, b.className] = [b.className, a.className];
    }
    bar.after(body);
    return page;
  };
  const busy = on => {
    document.body.classList.toggle('busy', on);
    if (!on) document.querySelectorAll('.chosen').forEach(x => x.classList.remove('chosen'));
  };
  const show = (page, scroll) => {
    const m = main(), box = m.getBoundingClientRect(), cover = m.cloneNode(false);
    cover.removeAttribute('data-testid');
    cover.id = 'ani-cover';
    cover.inert = true;                                     // only to look at
    Object.assign(cover.style, {position: 'fixed', zIndex: 1000, left: box.left + 'px', top: box.top + 'px', width: box.width + 'px',
      height: box.height + 'px', overflowY: 'scroll', background: getComputedStyle($('.stApp')).backgroundColor});
    cover.append(page);
    document.body.append(cover);
    cover.scrollTop = scroll;
  };
  // leave(): called at the click. arrive(): called when the server has drawn the new page.
  const leave = (search, {card = null, review = false, keepPlace = false} = {}) => {
    if (key(search) === key(shownSearch)) return;
    clearTimeout(typing);
    remember();
    $('#ani-cover')?.remove();
    const old = saved.get(key(search)), scroll = keepPlace && old ? old.scroll : 0;
    pending = {search, scroll, instant: Boolean(old || card || review)};
    document.body.classList.toggle('instant', pending.instant);
    if (old) show(old.page.cloneNode(true), scroll); else if (card || review) show(sketch(card), 0);
    shownSearch = search;
    clearTimeout(timer);
    timer = setTimeout(arrive, 8000, true);                 // never leave a copy on the screen
  };
  const ready = () => {
    const p = new URLSearchParams(pending.search);
    return p.get('page') === 'write' ? $('.stApp textarea') : p.has('anime') ? $('.stApp .hero, .stApp .empty') && !$('.stApp .grid') : $('.stApp .count') && !$('.stApp .hero');
  };
  function arrive(force) {
    if (!pending) return busy(false);
    if (!force && !ready()) return;
    main().scrollTop = pending.scroll;
    pending = null;
    clearTimeout(timer);
    busy(false);
    requestAnimationFrame(() => requestAnimationFrame(() => { if (!pending) $('#ani-cover')?.remove(); }));
  }

  // Links with class "nav" change page in the running session. Ctrl or middle click still opens a new tab.
  document.addEventListener('click', e => {
    if (e.target.closest('.st-key-hidden')) return;
    if (pending) { e.preventDefault(); e.stopImmediatePropagation(); return; }   // one page at a time, also for a double click
    if (e.target.closest('.stApp .st-key-load_more')) busy(true);
    if (e.target.closest('.stApp .st-key-nav_view')) { busy(true); leave(listOf(top.location.search)); }
    if (e.target.closest('.stApp .st-key-link-back')) { busy(true); leave(listOf(top.location.search), {keepPlace: true}); }
    if (e.target.closest('.stApp .st-key-nav_write')) { busy(true); leave('?page=write&' + listOf(top.location.search).slice(1), {review: true}); }
    const a = e.target.closest('a.nav');
    if (!a || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    const search = new URL(a.href).search;
    busy(true);
    leave(search, {card: a.matches('.poster') ? a : null});
    a.classList.add('chosen');
    top.history.pushState({}, '', top.location.pathname + search);
    if (outer) history.replaceState({}, '', location.pathname + search);
    press('visit');
  }, true);

  // Search: a short pause in typing presses Enter for the user. Draft: kept in this tab only, so it survives a refresh.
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

  // The app is working or has answered.
  new MutationObserver(() => {
    if ($('.stApp')?.dataset.testScriptState === 'running') return document.body.classList.add('busy');
    if (!pending) shownSearch = top.location.search;        // search, filter, or load more: same page, new address
    arrive();
    let tries = 0;                                          // drawing can end just after the script does
    const wait = () => { if (pending && tries++ < 60) { arrive(); requestAnimationFrame(wait); } };
    wait();
  }).observe($('.stApp'), {attributes: true, attributeFilter: ['data-test-script-state']});
})();
