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
