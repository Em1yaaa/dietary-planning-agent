(() => {
  const hero = document.getElementById('shanbaoGuideTrigger');
  const launcher = document.getElementById('zbLauncher');
  const guide = document.getElementById('shanbaoGuide');
  const closeButton = document.getElementById('shanbaoGuideClose');
  const chatButton = document.getElementById('shanbaoGuideChat');
  const canPopover = typeof guide.showPopover === 'function';
  if (!canPopover) document.body.append(guide);

  // Safari < 15.4 / Chrome < 86 不认识 :focus-visible，matches() 会直接抛 DOMException。
  // 这类浏览器不支持键盘焦点样式，退化为 false 即可。
  function matchesFocusVisible(element) {
    try {
      return element.matches(':focus-visible');
    } catch (error) {
      return false;
    }
  }

  let anchor = null;
  let pinned = false;
  let restoringFocus = false;
  let timer = 0;

  function position() {
    if (!anchor) return;
    const rect = anchor.getBoundingClientRect();
    const {width, height} = guide.getBoundingClientRect();
    const margin = 10, gap = 6;
    const maxX = innerWidth - margin - width, maxY = innerHeight - margin - height;
    let x = rect.left + (rect.width - width) / 2;
    let y = rect.top + (rect.height - height) / 2;
    if (rect.right + gap <= maxX) x = rect.right + gap;
    else if (rect.left - gap - width >= margin) x = rect.left - gap - width;
    else if (rect.bottom + gap <= maxY) y = rect.bottom + gap;
    else if (rect.top - gap - height >= margin) y = rect.top - gap - height;
    else y = maxY;
    guide.style.left = Math.round(Math.max(margin, Math.min(x, maxX))) + 'px';
    guide.style.top = Math.round(Math.max(margin, Math.min(y, maxY))) + 'px';
  }

  function show(origin) {
    clearTimeout(timer);
    if (launcher.getAttribute('aria-expanded') === 'true') return;
    anchor = origin;
    hero.setAttribute('aria-expanded', String(origin === hero));
    if (guide.hidden) {
      guide.hidden = false;
      if (canPopover) guide.showPopover();
    }
    position();
  }

  function hide(restore = false) {
    clearTimeout(timer);
    if (!anchor) return;
    const previous = anchor;
    anchor = null;
    pinned = false;
    hero.setAttribute('aria-expanded', 'false');
    if (canPopover) guide.hidePopover();
    guide.hidden = true;
    if (restore) {
      restoringFocus = true;
      previous.focus({preventScroll: true});
      restoringFocus = false;
    }
  }

  function leave() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!pinned && !guide.contains(document.activeElement) && !matchesFocusVisible(hero)) hide();
    }, 240);
  }
  for (const trigger of [hero, launcher]) {
    trigger.addEventListener('pointerenter', event => {
      if (event.pointerType === 'touch' || (pinned && anchor !== trigger)) return;
      clearTimeout(timer);
      timer = setTimeout(() => show(trigger), 120);
    });
    trigger.addEventListener('pointerleave', leave);
  }
  guide.addEventListener('pointerenter', () => clearTimeout(timer));
  guide.addEventListener('pointerleave', leave);

  hero.addEventListener('focus', () => {
    if (!restoringFocus && matchesFocusVisible(hero)) show(hero);
  });
  hero.addEventListener('click', event => {
    if (anchor === hero && pinned) { hide(); return; }
    show(hero);
    if (anchor !== hero) return;
    pinned = true;
    if (event.detail === 0) closeButton.focus({preventScroll: true});
  });
  hero.addEventListener('keydown', event => {
    if (event.key === 'Tab' && !event.shiftKey && anchor === hero) {
      event.preventDefault();
      closeButton.focus({preventScroll: true});
    }
  });
  launcher.addEventListener('click', () => hide());
  closeButton.addEventListener('click', () => hide(true));
  chatButton.addEventListener('click', () => { hide(); launcher.click(); });
  document.addEventListener('pointerdown', event => {
    if (anchor && !guide.contains(event.target) && !anchor.contains(event.target)) hide();
  });
  document.addEventListener('focusin', event => {
    if (anchor && !guide.contains(event.target) && event.target !== anchor) hide();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && anchor) {
      event.preventDefault();
      hide(guide.contains(document.activeElement) || document.activeElement === anchor);
    }
  });

  window.addEventListener('resize', position, {passive: true});
  window.addEventListener('scroll', () => {
    if (!anchor) return;
    const rect = anchor.getBoundingClientRect();
    if (rect.bottom <= 0 || rect.top >= innerHeight) hide();
    else position();
  }, {passive: true});
})();
