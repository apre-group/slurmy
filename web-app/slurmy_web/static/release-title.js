'use strict';
// About page: the title of this version's release. It exists only on GitHub, so it is asked for
// there, and remembered for when GitHub cannot be reached. Without it the line stays hidden.
(async () => {
  const line = document.getElementById('release-title'), tag = line?.dataset.tag;
  if (!tag) return;
  const key = 'slurmy-release-title-' + tag;
  const show = title => { line.textContent = title || ''; line.hidden = !title; };
  try { show(localStorage.getItem(key)); } catch {}
  try {
    const response = await fetch('https://api.github.com/repos/apre-group/slurmy/releases/tags/' + encodeURIComponent(tag),
      {credentials: 'omit', referrerPolicy: 'no-referrer'});
    if (!response.ok) return;
    const title = String((await response.json()).name || '').trim();
    // An untitled release is called by its tag, which the version already shows.
    show(title === tag ? '' : title);
    try { localStorage.setItem(key, line.textContent); } catch {}
  } catch {}
})();
