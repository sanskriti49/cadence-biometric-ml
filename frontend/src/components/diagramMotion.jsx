import { gsap } from "gsap";
import { useGSAP } from "@gsap/react";

export function registerDiagramMotion() {
  if (typeof window !== "undefined") gsap.registerPlugin(useGSAP);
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
