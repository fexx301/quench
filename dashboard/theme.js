'use strict';
// Light or dark: what the device says, until the visitor chooses. Loaded before the page is drawn, so that nothing flashes.
(() => {
  const root = document.documentElement, light = matchMedia('(prefers-color-scheme: light)');
  try {
    const kept = localStorage.getItem('theme');
    if (kept === 'light' || kept === 'dark') root.dataset.theme = kept;
  } catch { /* storage is off: follow the device */ }
  const now = () => root.dataset.theme || (light.matches ? 'light' : 'dark');
  const icon = inside => `<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inside}</svg>`;
  const sun = icon('<circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>');
  const moon = icon('<path d="M20 14.2A8.2 8.2 0 0 1 9.8 4a8.2 8.2 0 1 0 10.2 10.2z"/>');
  addEventListener('DOMContentLoaded', () => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'theme';
    const show = () => {
      const other = now() === 'light' ? 'dark' : 'light';
      button.innerHTML = other === 'light' ? sun : moon;
      button.title = `Switch to ${other} mode`;
      button.setAttribute('aria-label', button.title);
    };
    button.onclick = () => {
      root.dataset.theme = now() === 'light' ? 'dark' : 'light';
      try { localStorage.setItem('theme', root.dataset.theme); } catch { /* only for this visit then */ }
      show();
      dispatchEvent(new Event('themechange'));
    };
    light.addEventListener('change', show);
    show();
    document.querySelector('.top .pages').after(button);
  });
})();
