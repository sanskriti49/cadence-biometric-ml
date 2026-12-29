import { useState } from "react";
import Button from "./Button.jsx";

export const showCode = (code) => `${code.slice(0, 5)}-${code.slice(5)}`;

/** Says what the codes are for and where, because the file gets found long after today. */
export function codesText({ title, use, codes, username, site }) {
  return [title, `${username ? `Account: ${username}\n` : ""}Site: ${site}`, use, codes.map(showCode).join("\n"), ""].join("\n\n");
}

/** Keep one-time codes with one press. A finished download counts as saved. */
export default function SaveCodes({ file, title, use, codes, username, onSaved }) {
  const [copied, setCopied] = useState(false);
  const text = () => codesText({ title, use, codes, username, site: window.location.origin });
  function download() {
    const url = URL.createObjectURL(new Blob([text()], { type: "text/plain" }));
    const link = Object.assign(document.createElement("a"), { href: url, download: file });
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    onSaved();
  }
  return (
    <div className="cx-actions">
      <Button onClick={download}>Download codes</Button>
      <Button onClick={() => navigator.clipboard.writeText(text()).then(() => setCopied(true), () => setCopied(false))}>
        {copied ? "Copied" : "Copy codes"}
      </Button>
    </div>
  );
}
