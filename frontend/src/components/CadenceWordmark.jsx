const widths = [66, 124, 84, 142, 72, 104, 130];

/** The name set in its own rhythm: every letter has a different width. */
export default function CadenceWordmark() {
  return (
    <span className="cadence-wordmark" aria-hidden="true">
      {[..."cadence"].map((letter, index) => <span key={index} style={{ fontStretch: widths[index] + "%" }}>{letter}</span>)}
    </span>
  );
}
