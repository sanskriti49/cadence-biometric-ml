import gsap from "gsap";
import { useGSAP } from "@gsap/react";

gsap.registerPlugin(useGSAP);

export { gsap, useGSAP };

export function useEntrance(scope, key, selector) {
  useGSAP(() => {
    const media = gsap.matchMedia(scope);
    media.add("(prefers-reduced-motion: no-preference)", () => {
      gsap.fromTo(selector, { y: 12, opacity: .72 }, {
        y: 0, opacity: 1, duration: .42, stagger: .055, ease: "power3.out",
        clearProps: "transform,opacity",
      });
    });
    return () => media.revert();
  }, { scope, dependencies: [key, selector], revertOnUpdate: true });
}
