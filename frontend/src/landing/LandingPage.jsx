import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth.js";
import { Link } from "react-router";
import PublicHeader from "../components/PublicHeader.jsx";
import CadenceFooter from "../components/CadenceFooter.jsx";
import RhythmPlot, { TRACE_LENGTH } from "../components/RhythmPlot.jsx";
import LandingChapters from "./LandingChapters.jsx";
import { DeviceCue, HoldMarks, ScorePlate, ScoreStaff } from "../components/ScorePlate.jsx";
import LandingFaq from "./LandingFaq.jsx";
import "./landing-studio.css";

const example = {
	keyboard: [
		0, 0, 1, 1.4, 0, 2, 1, 0, 2.9, 1.3, 0.7, 0, 0, 1.8, 1.2, 0, 1, 2, 1.6, 0, 0,
		0, 0.7, 2.5, 1.5, 0, 2.15, 0.75, 1.3, 0, 0, 1.1, 2.1, 2.5, 0, 0, 0.8, 1.7,
		2.9, 0, 1.45, 1, 0, 1, 1.4, 0, 0, 0.9,
	],
	pointer: [
		1, 1.5, 2, 3, 4, 6, 4, 4, 2, 0, 0, 1.3, 2, 3.5, 5, 6.8, 7, 8, 9, 7, 5, 2, 1,
		0, 0, 0, 2.1, 4, 5, 7, 8, 5, 4, 2, 1, 0, 0, 1.2, 2.5, 3, 5.3, 7.2, 6.6, 5,
		4, 3, 1.5, 1,
	],
};

function TimingDemo({ canReplay, onReplay }) {
	const [trace, setTrace] = useState(null);
	const [replaying, setReplaying] = useState(false);
	const scope = useRef(null);
	const keyStarts = useRef(new Map());
	const previous = useRef(null);

	useEffect(() => {
		if (!replaying) return;
		if (!canReplay || matchMedia("(prefers-reduced-motion: reduce)").matches) {
			setReplaying(false);
			return;
		}
		const plot = scope.current?.querySelector(".rhythm-plot");
		const start = performance.now();
		let frame;
		function draw(now) {
			const progress = Math.min(1, (now - start) / 3200);
			plot?.style.setProperty("--played", progress);
			if (progress < 1) frame = requestAnimationFrame(draw);
			else setReplaying(false);
		}
		frame = requestAnimationFrame(draw);
		return () => {
			cancelAnimationFrame(frame);
			plot?.style.removeProperty("--played");
		};
	}, [canReplay, replaying]);

	function addPointer(magnitude) {
		setReplaying(false);
		setTrace((current) => {
			const next = current ?? { notes: [], pointer: Array(TRACE_LENGTH).fill(0) };
			return {
				notes: next.notes,
				pointer: [...next.pointer.slice(1), magnitude],
			};
		});
	}

	function handlePointer(event) {
		if (event.pointerType === "touch") return;
		const last = previous.current;
		if (last && event.timeStamp - last.at < 70) return;
		previous.current = {
			x: event.clientX,
			y: event.clientY,
			at: event.timeStamp,
		};
		if (last) {
			const speed =
				Math.hypot(event.clientX - last.x, event.clientY - last.y) /
				(event.timeStamp - last.at);
			if (speed > 0) addPointer(Math.min(9, 0.4 + speed * 5));
		}
	}

	const start = trace?.notes[0]?.start_ms ?? 0;
	const duration = trace?.notes.length ? Math.max(400, ...trace.notes.map((key) => key.end_ms - start + 25)) : undefined;
	const notes = trace?.notes.map((key) => ({ start_ms: key.start_ms - start, end_ms: key.end_ms - start }));
	return (
		<aside id="rhythm-demo" tabIndex={-1}
			className="landing-capture"
			ref={scope}
			data-route-reveal
			aria-labelledby="capture-heading"
		>
			<header className="capture-header">
				<h2 id="capture-heading">Try a rhythm trace</h2>
				<span className="capture-status" aria-live="polite">
					{trace
						? "Live in this browser"
						: replaying
							? "Playing example"
							: "Example trace"}
				</span>
			</header>
			<div
				className="capture-display"
				onPointerMove={handlePointer}
				onPointerLeave={() => {
					previous.current = null;
				}}
			>
				<RhythmPlot {...(trace ? { notes, pointer: trace.pointer, duration } : example)}
					replaying={replaying} showTiming />
			</div>
			<div className="capture-controls">
				<button
					type="button"
					className="capture-play"
					onClick={() => {
						setTrace(null);
					if (!replaying) onReplay();
					setReplaying(!replaying);
					}}
				>
					<span data-playing={replaying} aria-hidden="true" />
					{replaying ? "Stop example" : "Play example"}
				</button>
				<span>This demo stays in your browser.</span>
			</div>
			<div className="capture-body">
				<label htmlFor="hero-cadence-test">
					Type here or move your pointer across the trace.
				</label>
				<input
					id="hero-cadence-test"
					type="text"
					placeholder="Try typing here…"
					autoComplete="off"
					spellCheck={false}
					onKeyDown={(event) => {
						if (!event.repeat && !event.nativeEvent.isComposing)
							keyStarts.current.set(event.code, event.timeStamp);
					}}
					onKeyUp={(event) => {
						const start = keyStarts.current.get(event.code);
						keyStarts.current.delete(event.code);
						const end = event.timeStamp;
						if (start === undefined || end < start) return;
						setReplaying(false);
						setTrace((current) => ({
							notes: [...(current?.notes ?? []), { start_ms: start, end_ms: end }]
								.sort((a, b) => a.start_ms - b.start_ms).slice(-14),
							pointer: current?.pointer ?? Array(TRACE_LENGTH).fill(0),
						}));
					}}
					onBlur={() => keyStarts.current.clear()}
				/>
			</div>
		</aside>
	);
}

const workflow = [
  ["Create a passkey", "Use your device’s fingerprint, face, PIN or security key.", "verify"],
  ["Teach your rhythm", "Type and move your pointer at your usual pace.", "learn"],
  ["Work as usual", "Cadence checks active windows, usually 15 seconds each.", "check"],
];

function WorkflowPlate({ kind }) {
  return (
    <ScorePlate className="landing-workflow-plate">
      <ScoreStaff />
      {kind === "verify" && <>
        <path className="plate-rule" d="M120 10v92M18 56h204" />
        <DeviceCue />
      </>}
      {kind === "learn" && <>
        <HoldMarks marks={[[24, 46, 18], [51, 29, 12], [82, 57, 25], [125, 41, 12], [149, 47, 30], [200, 29, 15]]} />
        <path className="plate-match plate-stroke" d="M24 86c22 0 26-14 47-14s28 22 49 22 25-13 47-13 24 10 48-8" />
      </>}
      {kind === "check" && <>
        <path className="plate-strong plate-dash" d="M24 18v77m64-77v77m64-77v77m64-77v77" />
        <HoldMarks tone="match" marks={[[34, 44, 21], [66, 35, 10], [99, 31, 12], [122, 52, 21], [161, 43, 17], [187, 32, 21]]} />
        <path className="plate-match plate-stroke" d="M46 74l5 5 8-9m51 4 5 5 8-9m51 4 5 5 8-9" />
      </>}
    </ScorePlate>
  );
}

export default function LandingPage() {
	const session = useAuth();
	const [motion, setMotion] = useState(null);
	return (
		<div className="public-page">
			<PublicHeader />
			<main id="main-content" tabIndex={-1}>
				<section className="landing-stage" aria-labelledby="landing-title">
					<div className="public-wrap landing-intro">
						<div className="landing-copy">
							<h1 id="landing-title" data-route-reveal>
								Type as you
								<br />
								<em>always</em> do.
							</h1>
							<p className="landing-lede" data-route-reveal>
								Cadence checks your typing and pointer rhythm after sign-in.
								Your passkey confirms it’s you when the session needs a closer look.
							</p>
							<div className="public-actions" data-route-reveal>
								<Link
									className="public-button public-button-primary"
									to={session ? "/app" : "/register"}
								>
									{session ? "Open Cadence" : "Get started"}
								</Link>
								<Link
									className="public-button public-button-secondary"
									to="/guide"
								>
									Explore the rhythm guide
								</Link>
							</div>
						</div>
						<TimingDemo canReplay={motion === "hero"} onReplay={() => setMotion("hero")} />
					</div>
				</section>

				<section
					id="how-it-works"
					className="public-wrap landing-section"
					aria-labelledby="workflow-heading"
				>
					<h2 id="workflow-heading">How it works</h2>
					<ol className="landing-steps" role="list">
						{workflow.map(([heading, description, kind]) => (
							<li key={kind}>
								<WorkflowPlate kind={kind} />
								<h3>{heading}</h3>
								<p>{description}</p>
								{kind === "learn" && <Link className="public-text-link" to="/#rhythm-demo">Try the timing labels</Link>}
							</li>
						))}
					</ol>
					<Link className="public-text-link landing-section-link" to="/guide">
						See what a check looks like <span aria-hidden="true">↗</span>
					</Link>
				</section>

				<LandingChapters sessionDeskPath={session ? "/app" : "/register"}
					playingSecurity={motion === "security"} onPlaySecurity={() => setMotion("security")} />
				<LandingFaq />
			</main>
			<CadenceFooter />
		</div>
	);
}
