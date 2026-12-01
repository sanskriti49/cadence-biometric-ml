export default function Emblem({ size = 40, className = "" }) {
  return (
    <span className={`brand-mark ${className}`.trim()} style={{ "--mark-size": `${size}px` }} aria-hidden="true">
      <span className="brand-mark-orbit" />
      <span className="brand-mark-pulse"><i /><i /><i /></span>
    </span>
  );
}
