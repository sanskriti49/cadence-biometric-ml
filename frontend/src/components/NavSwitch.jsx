import { useLayoutEffect, useRef } from "react";

/** A row of links with one highlight that slides to the page you're on. */
export default function NavSwitch({ className = "", children, ...rest }) {
  const nav = useRef(null);
  useLayoutEffect(() => {
    const row = nav.current;
    const place = () => {
      const current = row.querySelector('[aria-current="page"]');
      row.toggleAttribute("data-marked", Boolean(current));
      if (!current) return;
      row.style.setProperty("--at", current.offsetLeft + "px");
      row.style.setProperty("--wide", current.offsetWidth + "px");
    };
    place();
    const sizes = new ResizeObserver(place);
    sizes.observe(row);
    return () => sizes.disconnect();
  });
  return (
    <nav ref={nav} className={`site-nav-switch ${className}`.trim()} {...rest}>
      <span className="nav-thumb" aria-hidden="true" />
      {children}
    </nav>
  );
}
