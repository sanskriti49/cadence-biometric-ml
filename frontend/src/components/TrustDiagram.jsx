import { lazy, Suspense, useId, useRef, useState } from "react";
import { useLocation } from "react-router";
import "./trust-diagram.css";

const DiagramMotion = lazy(async () => {
  try {
    const module = await import("./diagramMotion.jsx");
    module.registerDiagramMotion();
    return module;
  } catch {
    return { default: () => null };
  }
});

export function DiagramArrow({ animate = true }) {
  return (
    <svg className="diagram-arrow" viewBox="0 0 30 16" width="30" height="16" aria-hidden="true">
      <path pathLength="1" data-diagram-line={animate ? "" : undefined} d="M2 8h25m-5-5 5 5-5 5" />
    </svg>

  );
}

export default function TrustDiagram(props) {
  const { pathname } = useLocation();
  return <DiagramFrame key={pathname} {...props} />;

}

function DiagramFrame({ title, description, children, onPlay, active = true }) {
  const id = useId();
  const diagram = useRef(null);
  const [played, setPlayed] = useState(false);
  return (
    <figure className="trust-diagram" aria-labelledby={id} aria-describedby={id + "-description"}>
      <figcaption className="trust-diagram-caption">
        <div>
          <h3 id={id}>{title}</h3>

          <p id={id + "-description"}>{description}</p>

        </div>

        <button type="button" className="trust-diagram-play" aria-disabled={played}
          onClick={() => {
            if (played || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
            onPlay?.();
            setPlayed(true);
          }}>
          Play sequence
        </button>

      </figcaption>

      <div className="trust-diagram-body" ref={diagram}>
        {children}
        {played && active && <Suspense fallback={null}><DiagramMotion diagram={diagram} /></Suspense>}
      </div>

    </figure>

  );
}
