(() => {
  const feed = document.querySelector('.feed');
  const list = feed.querySelector('ul');
  const toggle = feed.querySelector('button');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let paused = reduced.matches, hovered = false, visible = false, timer, slide;
  function refresh() {
    clearTimeout(timer);
    if (slide) { slide.cancel(); slide = null; }
    toggle.setAttribute('aria-pressed', String(paused));
    toggle.title = paused ? '继续滚动' : '暂停滚动';
    toggle.setAttribute('aria-label', toggle.title);
    if (paused || hovered || !visible || document.hidden) return;
    timer = setTimeout(() => {
      const first = list.firstElementChild;
      slide = list.animate([
        { transform: 'translateY(0)' },
        { transform: 'translateY(-' + first.offsetHeight + 'px)' }
      ], { duration: reduced.matches ? 0 : 470, easing: 'cubic-bezier(.28,.72,.24,1)' });
      slide.onfinish = () => {
        list.append(first); slide = null; refresh();
      };
    }, 3200);
  }
  toggle.addEventListener('click', () => { paused = !paused; refresh(); });
  feed.querySelector('.feed-window').addEventListener('pointerenter', () => { hovered = true; refresh(); });
  feed.querySelector('.feed-window').addEventListener('pointerleave', () => { hovered = false; refresh(); });
  new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; refresh(); }).observe(feed);
  reduced.addEventListener('change', () => { paused = reduced.matches; refresh(); });
  document.addEventListener('visibilitychange', refresh);
})();
