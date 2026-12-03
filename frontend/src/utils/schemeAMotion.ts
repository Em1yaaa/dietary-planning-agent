import { useEffect } from "react";

const REVEAL_SELECTOR = [
  ".product-hero",
  ".report-hero",
  ".page-intro",
  ".view-head",
  ".report-metric-grid > article",
  ".dash-figures > article",
  ".home-shortcuts > button",
  ".member-score",
  ".product-card",
  ".report-panel",
  ".library-card",
  ".menu-dish",
  ".eval-hero",
  ".metric-panel",
  ".fridge-item",
  ".appliance-card",
  ".saved-plan-open",
].join(", ");

const SHEEN_SELECTOR =
  ".product-card, .glass, .report-panel, .report-metric-grid article, .dash-figures article";

const COUNT_SELECTOR = [
  ".report-metric-grid b",
  ".dash-figures strong",
  ".eval-hero strong",
  ".family-overview b",
  ".score-number strong",
].join(", ");

const BAR_SELECTOR =
  ".dash-meter i, .dash-bands i > b, .metric-row i, .report-food-bars i, .product-menu-dish .readiness-line > i";

/**
 * 独立 Scheme-A 动效 Hook：
 * - 全局暖金光晕坐标（--sa-gx / --sa-gy）与卡片局部釉面微光（--sa-cx / --sa-cy）
 * - 切换页面及接口数据返回后的阶梯入场动画（--stagger）
 * - 进度条交错生长延迟（--sa-bar-delay）
 * - SVG 折线图与趋势曲线动态绘制（stroke-dashoffset）
 * - KPI 与健康分数字丝滑滚动计数（离开或卸载时安全清理）
 */
export function useSchemeAMotion(activeKey: string) {
  useEffect(() => {
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const rafIds: number[] = [];
    const restoreFns: Array<() => void> = [];

    const onGlobalPointerMove = (e: PointerEvent) => {
      if (reduced) return;
      document.documentElement.style.setProperty("--sa-gx", `${e.clientX}px`);
      document.documentElement.style.setProperty("--sa-gy", `${e.clientY}px`);
      const target = e.target as HTMLElement | null;
      const card = target?.closest?.<HTMLElement>(SHEEN_SELECTOR);
      if (card) {
        const rect = card.getBoundingClientRect();
        card.style.setProperty("--sa-cx", `${Math.round(e.clientX - rect.left)}px`);
        card.style.setProperty("--sa-cy", `${Math.round(e.clientY - rect.top)}px`);
      }
    };
    window.addEventListener("pointermove", onGlobalPointerMove, { passive: true });

    const root = document.getElementById("content");
    if (!root) {
      return () => window.removeEventListener("pointermove", onGlobalPointerMove);
    }

    // 切换标签页时允许重新播放入场动效
    root.querySelectorAll<HTMLElement>("[data-sa-reveal]").forEach((el) => {
      el.removeAttribute("data-sa-reveal");
      el.classList.remove("song-reveal");
    });

    const animateCountUp = (el: HTMLElement) => {
      if (reduced || el.dataset.saCounted === "1") return;
      const textNode = Array.from(el.childNodes).find(
        (n) => n.nodeType === Node.TEXT_NODE && /\d/.test(n.textContent || ""),
      );
      if (!textNode || !textNode.textContent) return;
      const raw = textNode.textContent;
      const match = raw.match(/(\d+(?:,\d{3})*(?:\.\d+)?)/);
      if (!match) return;
      const numeric = parseFloat(match[1].replace(/,/g, ""));
      if (!Number.isFinite(numeric) || numeric <= 0) return;

      el.dataset.saCounted = "1";
      const decimals = (match[1].split(".")[1] || "").length;
      const hasComma = match[1].includes(",");
      const prefix = raw.slice(0, match.index);
      const suffix = raw.slice((match.index || 0) + match[1].length);
      const start = performance.now() + 80;
      const duration = 680;
      let stopped = false;

      const formatVal = (val: number) => {
        const fixed = val.toFixed(decimals);
        if (!hasComma) return fixed;
        const [intPart, frac] = fixed.split(".");
        return intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (frac ? `.${frac}` : "");
      };

      const step = (now: number) => {
        if (stopped || !textNode.isConnected) return;
        const p = Math.max(0, Math.min(1, (now - start) / duration));
        const eased = 1 - Math.pow(1 - p, 3);
        textNode.textContent = prefix + formatVal(numeric * eased) + suffix;
        if (p < 1) {
          rafIds.push(requestAnimationFrame(step));
        } else {
          textNode.textContent = raw;
        }
      };

      restoreFns.push(() => {
        stopped = true;
        if (textNode.isConnected) textNode.textContent = raw;
      });
      rafIds.push(requestAnimationFrame(step));
    };

    const applyMotion = () => {
      const targets = root.querySelectorAll<HTMLElement>(REVEAL_SELECTOR);
      let newlyAdded = 0;
      targets.forEach((el) => {
        if (el.dataset.saReveal === "1") return;
        el.dataset.saReveal = "1";
        if (!reduced) {
          el.classList.add("song-reveal");
          el.style.setProperty("--stagger", `${Math.min(newlyAdded * 42, 420)}ms`);
        }
        newlyAdded += 1;
      });

      root.querySelectorAll<HTMLElement>(BAR_SELECTOR).forEach((bar, i) => {
        if (bar.dataset.saBar === "1") return;
        bar.dataset.saBar = "1";
        bar.style.setProperty("--sa-bar-delay", `${Math.min(100 + i * 45, 520)}ms`);
      });

      root.querySelectorAll<HTMLElement>(COUNT_SELECTOR).forEach(animateCountUp);

      if (!reduced) {
        root.querySelectorAll<SVGPolylineElement>("svg polyline").forEach((line, idx) => {
          if (line.dataset.saDrawn === "1") return;
          try {
            const len = line.getTotalLength();
            if (!len || !Number.isFinite(len)) return;
            line.dataset.saDrawn = "1";
            line.style.strokeDasharray = String(len);
            line.style.strokeDashoffset = String(len);
            line.style.transition = `stroke-dashoffset 1.1s cubic-bezier(.16,1,.3,1) ${120 + idx * 90}ms`;
            rafIds.push(
              requestAnimationFrame(() => {
                line.style.strokeDashoffset = "0";
              }),
            );
          } catch {
            // SVG 尚未完成布局时跳过
          }
        });
      }
    };

    applyMotion();

    let timer = 0;
    const observer = new MutationObserver(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(applyMotion, 36);
    });
    observer.observe(root, { childList: true, subtree: true });

    return () => {
      window.clearTimeout(timer);
      observer.disconnect();
      rafIds.forEach((id) => cancelAnimationFrame(id));
      restoreFns.forEach((fn) => fn());
      window.removeEventListener("pointermove", onGlobalPointerMove);
    };
  }, [activeKey]);
}
