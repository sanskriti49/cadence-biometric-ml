import { useEffect, useRef, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import LivePrint from "../../components/LivePrint.jsx";
import Critter from "../../critters/Critter.jsx";
import useMonitor from "../../hooks/useMonitor.js";
import { errorMessage } from "../../lib/messages.js";

const prompts = [
	"Describe your favourite place.",
	"Tell me about your ideal weekend.",
	"How do you make your favourite meal?",
	"Talk about a movie you enjoyed.",
	"Describe your daily routine.",
	"What's something new you'd like to learn?",
	"Tell me about a memorable day.",
	"Describe your dream vacation.",
	"What do you love doing in your free time?",
	"Recommend a book, show, or game.",
];
const PRINT = [5, 9, 4, 6, 11, 5];

function Samples({ name, count, needed, note }) {
	const collected = Math.min(count, needed);
	return (
		<div className="samples">
			<p>
				<strong>{name}</strong>{" "}
				<span>
					{collected === needed ? "Done" : `${collected} of ${needed}`}
					{note && collected < needed ? `, ${note}` : ""}
				</span>
			</p>
			<progress
				className="sr-only"
				max={needed}
				value={collected}
				aria-label={name + " samples"}
			/>
			<div className="samples-row" aria-hidden="true">
				{Array.from({ length: needed }, (_, index) => (
					<span key={index} data-filled={index < collected || undefined}>
						{PRINT.map((_, bar) => (
							<i
								key={bar}
								style={{ flexGrow: PRINT[(bar + index) % PRINT.length] }}
							/>
						))}
					</span>
				))}
			</div>
		</div>
	);
}

export default function Teach({ token, status, busy, onSave, onCancel }) {
	const [stage, setStage] = useState("intro");
	const [samples, setSamples] = useState([]);
	const [counts, setCounts] = useState({ keyboard: 0, pointer: 0 });
	const [hint, setHint] = useState("");
	const [prompt, setPrompt] = useState(() =>
		Math.floor(Math.random() * prompts.length),
	);
	const [presses, setPresses] = useState(0);
	const input = useRef(null);
	const { minimum_per_input: needed = 5, maximum } = status.enrollment_windows;
	const enoughTyping = counts.keyboard >= needed;
	const enoughPointer = counts.pointer >= needed;
	const done = (enoughTyping && enoughPointer) || samples.length >= maximum;
	const monitor = useMonitor({
		enabled: stage === "practicing" && !done && !busy,
		durationMs: status.window_seconds * 1000,
		requestTicket: async () => "local",
		submit: async (_, recording, signal) => ({
			recording,
			quality: await cadence(token, "/enrollment/sample", {
				body: { recording, consent: true },
				signal,
			}),
		}),
		onResult: ({ recording, quality }) => {
			const adds =
				(quality.keyboard && !enoughTyping) ||
				(quality.pointer && !enoughPointer);
			if (!adds) {
				setHint(
					!enoughTyping
						? "That stretch was too short to learn from. Keep typing."
						: "Move your mouse around the page the way you normally would.",
				);
				return;
			}
			setHint("");
			setSamples((rows) => [...rows, recording]);
			setCounts((current) => ({
				keyboard: current.keyboard + Number(quality.keyboard),
				pointer: current.pointer + Number(quality.pointer),
			}));
		},
		onError: (error) => setHint(errorMessage(error)),
	});

	useEffect(() => {
		if (stage === "practicing") input.current?.focus();
	}, [stage]);

	const finished = done && enoughTyping;
	const message =
		stage === "paused"
			? "Paused. Your progress is kept."
			: finished
				? "That’s enough to learn your rhythm. Confirm with your passkey to finish."
				: hint ||
					(enoughTyping
						? "Typing is done. Save now, or move your mouse for a while to add it too."
						: "");
	return (
		<section className="setup" aria-labelledby="teach-title">
			<header className="hero">
				<h1 id="teach-title">
					{status.revision
						? "Teach Cadence again"
						: "Teach Cadence your rhythm"}
				</h1>
				<p>
					Type for about two minutes, the way you always do. Cadence learns your
					timing, not your words.
				</p>
			</header>

			<div className="sheet">
				<Critter
					who="tap"
					className="sheet-critter"
					typing
					up={presses ? presses % 2 : null}
					mood={finished ? "happy" : stage === "paused" ? "asleep" : "calm"}
				/>
				{stage === "intro" ? (
					<>
						<p className="sheet-prompt" aria-live="polite">
							{prompts[prompt]}
						</p>
						<div className="cx-actions">
							<Button
								variant="primary"
								disabled={busy}
								onClick={() => setStage("practicing")}
							>
								Agree and start
							</Button>
							<Button
								onClick={() =>
									setPrompt((current) => (current + 1) % prompts.length)
								}
							>
								Different question
							</Button>
							{onCancel && <Button onClick={onCancel}>Cancel</Button>}
						</div>
						<p className="sheet-note">
							You agree to send Cadence the timing of your keys and mouse. What
							you write stays in this browser.
						</p>
					</>
				) : (
					<>
						<p className="sheet-prompt sheet-prompt--small">
							{prompts[prompt]}
						</p>
						<label className="cx-field">
							<span>Write here (this text is not saved)</span>
							<textarea
								ref={input}
								rows={5}
								autoComplete="off"
								spellCheck={false}
								disabled={busy || stage === "paused"}
								onKeyDown={(event) =>
									!event.repeat && setPresses((count) => count + 1)
								}
							/>
						</label>
						{!done && (
							<LivePrint
								phase={monitor.phase}
								signal={monitor.signal}
								seconds={status.window_seconds}
								countdown="Sample ready in"
							/>
						)}
						<p className="sheet-note sheet-message" role="status">
							{message}
						</p>
						<div className="cx-actions">
							<Button
								variant="primary"
								disabled={!enoughTyping || busy}
								onClick={() => onSave(samples)}
							>
								{busy ? "Waiting for your passkey" : "Save with passkey"}
							</Button>
							{!done && (
								<Button
									disabled={busy}
									onClick={() =>
										setStage(stage === "paused" ? "practicing" : "paused")
									}
								>
									{stage === "paused" ? "Keep going" : "Take a break"}
								</Button>
							)}
							{onCancel && (
								<Button disabled={busy} onClick={onCancel}>
									Cancel
								</Button>
							)}
						</div>
					</>
				)}
			</div>

			<div
				className="samples-group"
				role="group"
				aria-label="Practice progress"
			>
				<Samples name="Typing" count={counts.keyboard} needed={needed} />
				<Samples
					name="Mouse"
					count={counts.pointer}
					needed={needed}
					note="optional"
				/>
			</div>
		</section>
	);
}
