import { createContext, useCallback, useContext, useLayoutEffect, useMemo, useRef, useState } from "react";
import { UNSAFE_LocationContext as LocationContext } from "react-router";
import gsap from "gsap";

// The same uneven widths as a typing print. The curtain's first frame is also in index.html.
const BARS = [5, 9, 4, 6, 11, 5, 4, 8, 6, 10, 5, 7];
const LOADER = [5, 9, 4, 11, 6];
const FIRST_LOOK_MS = 750, LONGEST_WAIT_MS = 8000;
const uneven = (index) => ((index * 5) % BARS.length) * .018;
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

const Hold = createContext(() => {});

/** Keep the loader up while `active`, for a page that isn't ready to be seen yet. */
export function useHoldCurtain(active) {
  const hold = useContext(Hold);
  useLayoutEffect(() => {
    if (!active) return;
    hold(1);
    return () => hold(-1);
  }, [active, hold]);
}

export function PageLoading() {
  useHoldCurtain(true);
  return <main id="main-content" className="route-message" role="status"><span className="sr-only">Loading</span></main>;
}

/**
 * Plays between two pages: bars rise over the old one, the page changes underneath, and the bars
 * leave once the new one is ready. Tabs inside the app only fade, so moving around stays quick.
 * The old page keeps seeing its own address until it is covered.
 */
export default function PageTransition({ groupOf, children }) {
  const next = useContext(LocationContext);
  const [shown, setShown] = useState(next);
  const latest = useRef(next);
  latest.current = next;
  const curtain = useRef(null), page = useRef(null), motion = useRef(null);
  const covered = useRef(true), holds = useRef(0), first = useRef(true), waiting = useRef(0);

  const open = useCallback(() => {
    clearTimeout(waiting.current);
    if (!covered.current) return;
    covered.current = false;
    first.current = false;
    motion.current?.kill();
    const bars = curtain.current.querySelectorAll(".curtain-bars i");
    if (still()) {
      gsap.set(curtain.current, { autoAlpha: 0 });
      return;
    }
    motion.current = gsap.timeline()
      .to(".curtain-loader", { autoAlpha: 0, duration: .15 })
      .set(bars, { transformOrigin: "50% 0%" })
      .to(bars, { scaleY: 0, duration: .5, ease: "power3.inOut", stagger: uneven }, "<.05")
      .set(curtain.current, { autoAlpha: 0 });
  }, []);

  /** Leave once nothing holds the curtain. The first visit also waits for fonts, so no text jumps. */
  const settle = useCallback(() => {
    clearTimeout(waiting.current);
    if (!covered.current) return;
    if (holds.current > 0) {
      waiting.current = setTimeout(open, LONGEST_WAIT_MS);
      return;
    }
    const wait = first.current ? Math.max(0, FIRST_LOOK_MS - performance.now()) : 40;
    const fonts = first.current && document.fonts?.status === "loading"
      ? Promise.race([document.fonts.ready, new Promise((done) => setTimeout(done, 1500))]) : null;
    waiting.current = setTimeout(async () => {
      if (fonts) await fonts;
      if (holds.current === 0) open();
    }, wait);
  }, [open]);

  const hold = useCallback((change) => {
    holds.current += change;
    settle();
  }, [settle]);

  useLayoutEffect(() => {
    if (next === shown) return;
    const from = shown.location.pathname, to = next.location.pathname;
    if (covered.current || still() || groupOf(from) === groupOf(to)) {
      setShown(next);
      return;
    }
    clearTimeout(waiting.current);
    motion.current?.kill();
    const bars = curtain.current.querySelectorAll(".curtain-bars i");
    motion.current = gsap.timeline()
      .set(".curtain-loader", { autoAlpha: 0 })
      .set(bars, { transformOrigin: "50% 100%" })
      .set(curtain.current, { autoAlpha: 1 })
      .to(bars, { scaleY: 1, duration: .36, ease: "power3.inOut", stagger: uneven })
      .call(() => {
        covered.current = true;
        setShown(latest.current);
      })
      // Only seen when the next page takes a moment.
      .to(".curtain-loader", { autoAlpha: 1, duration: .2 }, "+=.25");
  }, [next, shown, groupOf]);

  const previous = useRef(shown.location.pathname);
  useLayoutEffect(() => {
    const moved = previous.current !== shown.location.pathname;
    previous.current = shown.location.pathname;
    if (covered.current) settle();
    else if (moved && !still()) {
      const parts = page.current.querySelectorAll("main > *");
      gsap.fromTo(parts, { opacity: 0, y: 14 },
        { opacity: 1, y: 0, duration: .4, ease: "power2.out", stagger: .05, clearProps: "opacity,transform" });
    }
  }, [shown, settle]);

  const content = useMemo(() => children(shown.location.pathname), [children, shown]);
  return (
    <Hold.Provider value={hold}>
      <div ref={page}>
        <LocationContext.Provider value={shown}>{content}</LocationContext.Provider>
      </div>
      <div className="curtain" ref={curtain} aria-hidden="true">
        <div className="curtain-bars">{BARS.map((width, i) => <i key={i} style={{ flexGrow: width }} />)}</div>
        <div className="curtain-loader">{LOADER.map((width, i) => <i key={i} style={{ width: width * 2.2 + "px" }} />)}</div>
      </div>
    </Hold.Provider>
  );
}
