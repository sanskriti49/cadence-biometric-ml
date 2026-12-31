const lanes = [
  ["While you work", "When keys go down and up, and how the mouse moves", "The result, plus a fingerprint of the sample for 24 hours to block replays"],
  ["When you teach Cadence", "The same timing, a few samples of it", "Your rhythm, encrypted, once you save it with your passkey"],
  ["When you report a problem", "What you write, your browser’s name, and why it locked", "The report, with this session’s last few check results, for the admin. Answered reports go after about six months"],
  ["When you save a note", "The note’s text, only when you press Save", "The note, encrypted and stored apart from your rhythm"],
];

export default function PrivacyFlow() {
  return (
    <>
      <dl className="privacy-lanes">
        {lanes.map(([when, sent, kept]) => (
          <div key={when}>
            <h3>{when}</h3>
            <div><dt>Sent</dt><dd>{sent}</dd></div>
            <div><dt>Kept</dt><dd>{kept}</dd></div>
          </div>
        ))}
      </dl>
      <div className="privacy-never">
        <h3>Never sent with your rhythm</h3>
        <p>The letters you type. Which key you pressed is used only inside your browser, to match each press with its release. Password fields and fields marked private are skipped, and so is touch.</p>
      </div>
      <p className="privacy-fine"><strong>Your passkey.</strong> Cadence stores only its public half. Your device or passkey provider keeps the private half.</p>
      <p className="privacy-fine"><strong>Your authenticator app.</strong> If you add one, Cadence keeps its key encrypted, and only fingerprints of your backup codes. It never learns your phone number or email.</p>
      <p className="privacy-fine"><strong>If you delete your account.</strong> Everything above goes at once, with your username, passkey record and reports. A server backup made earlier can still hold a copy until that backup is thrown away.</p>
      <p className="privacy-fine"><strong>If you delete your rhythm.</strong> Your checks, sample fingerprints, study runs and saved note go too. Reports you sent keep your words but lose their check results. Your account and passkey stay.</p>
    </>
  );
}
