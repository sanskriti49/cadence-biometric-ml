import { gsap } from "gsap";
import { useGSAP } from "@gsap/react";

export function registerDiagramMotion() {
  if (typeof window !== "undefined") gsap.registerPlugin(useGSAP);
}

export default function DiagramMotion({ diagram }) {
  useGSAP(() => {
    const media = gsap.matchMedia(diagram);
    let started = false;
    media.add("(prefers-reduced-motion: no-preference)", () => {
      if (started) return;
      started = true;
      const cues = diagram.current.querySelectorAll("[data-diagram-cue], [data-diagram-line]");
      const timeline = gsap.timeline({ defaults: { duration: .25, ease: "power1.out" } });
      for (const cue of cues) {
        if (cue.hasAttribute("data-diagram-line")) {
          timeline.fromTo(cue, { strokeDashoffset: 1 }, { strokeDashoffset: 0, immediateRender: true });
        } else {
          timeline.fromTo(cue, { opacity: .25, scaleX: .45 }, { opacity: 1, scaleX: 1, immediateRender: true });
        }
      }
    });
    return () => media.revert();
  }, { scope: diagram });
  return null;
}

export function TimingPlayback({ scope, onPosition, onFinish }) {
  useGSAP(() => {
    const media = gsap.matchMedia(scope);
    media.add({
      play: "(prefers-reduced-motion: no-preference)",
      reduce: "(prefers-reduced-motion: reduce)",
    }, ({ conditions }) => {
      if (conditions.reduce) {
        onPosition(15);
        onFinish();
        return;
      }
      const cursor = { seconds: 0 };
      let lastPosition = 0;
      gsap.to(cursor, { seconds: 15, duration: 4.5, ease: "none",
        onUpdate: () => {
          // Reverting the tween resets its cursor. Keep the visible position on cleanup.
          if (cursor.seconds < lastPosition) return;
          lastPosition = cursor.seconds;
          onPosition(cursor.seconds);
        },
        onComplete: () => {
          onPosition(15);
          onFinish();
        } });
    });
    return () => media.revert();
  }, { scope });
  return null;
}
