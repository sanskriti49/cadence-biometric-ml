import { useMemo } from "react";
import { encode } from "uqr";

/** Drawn here, in the browser: the text inside may be a secret, so it must not reach an image service. */
export default function QrCode({ text, label }) {
  const { size, path } = useMemo(() => {
    const { size: width, data } = encode(text, { ecc: "M", border: 3 });
    return { size: width, path: data.map((row, y) => row.map((dark, x) => (dark ? `M${x} ${y}h1v1h-1z` : "")).join("")).join("") };
  }, [text]);
  return (
    <svg className="qr" viewBox={`0 0 ${size} ${size}`} role="img" aria-label={label} shapeRendering="crispEdges">
      <path fill="#fff" d={`M0 0h${size}v${size}H0z`} /><path fill="#000" d={path} />
    </svg>
  );
}
