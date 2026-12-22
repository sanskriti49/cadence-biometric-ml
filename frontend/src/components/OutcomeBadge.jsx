import { OUTCOMES } from "../lib/outcomes.js";
import "./outcome-badge.css";

export default function OutcomeBadge({ observation, iconOnly = false }) {
  const outcome = OUTCOMES[observation];
  if (!outcome) return null;
  return (
    <span className="outcome-badge" data-tone={outcome.tone}>
      <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6">
        {outcome.shape === "check" && <>
          <circle cx="10" cy="10" r="8" fill="currentColor" stroke="none" />
          <path className="outcome-cutout" d="m6 10 2.5 2.5 5-5" />
        </>}

        {outcome.shape === "half" && <>
          <circle cx="10" cy="10" r="7" />
          <path d="M10 3a7 7 0 0 0 0 14Z" fill="currentColor" stroke="none" />
        </>}

        {outcome.shape === "triangle" && <>
          <path d="M10 2.25 19 17H1Z" strokeLinejoin="round" />
          <path d="M10 7v4.5m0 1.75v1.5" />
        </>}

        {outcome.shape === "dashed" && <circle cx="10" cy="10" r="7" strokeDasharray="2.25 2.1" />}
      </svg>

      <span className={iconOnly ? "sr-only" : undefined}>{outcome.label}</span>

    </span>

  );
}
