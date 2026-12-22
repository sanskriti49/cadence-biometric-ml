import { ScorePlate } from "./ScorePlate.jsx";
import "./editorial-art.css";

function Face({ x, y, flip = false }) {
  return <g transform={'translate(' + x + ' ' + y + ') scale(' + (flip ? -1 : 1) + ' 1)'}>
    <path className="ea-paper" d="M-17 0q-1-23 20-22 15 0 17 19l7 8-9 3q0 14-12 15h-12l-4 13-19-6 8-15Z" />
    <path className="ea-red" d="M-20 11q-13-25 7-35 14-8 26 3-6 9-20 11l-8 19Z" />
    <path d="M12 0h1m-1 12 5-1" />
  </g>;

}

function Ticket({ x, y, angle = 0, tone = "paper" }) {
  return <g transform={'translate(' + x + ' ' + y + ') rotate(' + angle + ')'}>
    <path className={'ea-' + tone} d="M-24-15h48v9q-12 6 0 12v9h-48V6q12-6 0-12Z" />
    <path d="M-10-3H9m-19 7H2" />
  </g>;

}

function Keyboard() {
  return <g>
    <path className="ea-blue" d="m48 71 104-26 39 49-107 28Z" />
    <path className="ea-paper" d="m48 65 104-26 39 49-107 28Z" />
    <path d="m59 75 103-26m-92 38 102-26m-92 38 101-26M74 60l23 28m-5-32 23 28m-5-32 23 28m-5-32 23 28m-4-32 22 28m-70 30 48-12" />
    <path className="ea-red" d="M31 19q19-14 31-3l38 47q4 7-3 10-4 2-9-3L65 48l10 17q3 7-4 9-4 1-8-4L37 43l-13 3-10-9Z" />
  </g>;

}

function Device({ x = 143, y = 60 }) {
  return <g transform={'translate(' + x + ' ' + y + ') rotate(11)'}>
    <rect className="ea-blue" x="-22" y="-37" width="49" height="78" rx="10" />
    <rect className="ea-paper" x="-28" y="-40" width="49" height="78" rx="10" />
    <path d="M-13-32H6m-15 61h10" />
    <path className="ea-red" d="m-5-21 19 20-19 19-19-19Z" />
    <path className="ea-light" d="m-12-1 5 5 9-11" />
  </g>;

}

const scenes = {
  "home-verify": <><circle className="ea-wash" cx="135" cy="63" r="51" /><Ticket x={67} y={63} angle={-16} tone="gold" /><Device /><path d="m183 39 19-13m-17 24 22-3m-18 12 14 5" /></>,

  "home-learn": <><path className="ea-wash" d="M24 19Q170-7 214 68Q160 124 36 106Z" /><Keyboard /><path d="m103 31 4-12m4 20 12-9m-22 8-5-9" /></>,

  "home-check": <><path className="ea-blue" d="m43 92 80-64 68 60-83 32Z" /><path className="ea-paper" d="m43 80 80-62 68 58-83 33Z" /><path d="m79 77 48-37m-33 52 52-38" /><circle className="ea-red" cx="155" cy="54" r="25" /><path className="ea-light" d="M138 54h7l5-8 7 15 5-7h9" /><path d="m174 72 23 22" /></>,

  "why": <><path className="ea-wash" d="M12 79q57-94 196-57l21 43-43 46H21Z" /><Face x={53} y={48} /><Face x={187} y={49} flip /><path className="ea-red" d="m87 90 46-40 28 20-47 37Z" /><path d="m96 91 45-37m-36 43 45-37m-31 3 26 20m-37-10 25 20m-36-11 26 20" /><path d="M92 40q29-24 56-6m-7-10 7 10-11 4" /></>,

  "handover": <><path className="ea-wash" d="M15 65Q86-18 223 36v66H15Z" /><Face x={62} y={49} /><Face x={170} y={50} flip /><path d="M83 100h70m-10-8 10 8-10 8" /></>,

  "repeat": <><path className="ea-wash" d="M24 76 87 9l132 31-28 70H44Z" /><Ticket x={65} y={50} angle={-14} /><Ticket x={115} y={69} angle={8} tone="gold" /><Ticket x={168} y={54} angle={-13} tone="gold" /><path d="M77 95q48 19 95-7" /></>,

  "verify": <><circle className="ea-wash" cx="128" cy="64" r="53" /><Device x={122} /><path d="m48 42 22 12m-28 4 24 5m98-28 23-13m-16 27 29-4m-22 12 16 7" /></>,

  "check": <><path className="ea-wash" d="M20 66Q87 9 220 26v66L61 117Z" /><path className="ea-blue" d="M15 56h88l21 18H99v23H35V75H15Zm173-9h28v48h-57V56Z" /><path d="M29 81h61m76-5h41m-30-15h28m-96 23q25 13 54-6" /><Ticket x={121} y={48} angle={-19} tone="red" /></>,

  "practice": <><circle className="ea-wash" cx="119" cy="62" r="53" /><path className="ea-blue" d="M62 57h112l-16 52H79Z" /><path className="ea-paper" d="M57 50h122v17H57Z" /><path d="M106 81h27" /><Ticket x={90} y={31} angle={-23} /><Ticket x={148} y={27} angle={18} tone="red" /></>,

  "note": <><path className="ea-wash" d="M18 61Q89 3 222 31l-12 78H34Z" /><path className="ea-blue" d="m65 39 112 16-8 52-112-16Z" /><path className="ea-paper" d="m65 38 45 36 67-19m-56 12 48 40m-112-16 42-25" /><path className="ea-red" d="m90 26 55-11 7 35-55 11Z" /><path d="m100 36 35-7m-33 15 23-4M27 55l25 4M20 69l31 4m146-2 17-10m-19 20 25-4" /></>,

  "input": <><path className="ea-wash" d="M17 45q89-54 202 4l-16 61H24Z" /><Keyboard /></>,

  "window": <><circle className="ea-wash" cx="119" cy="63" r="51" /><circle className="ea-blue" cx="124" cy="64" r="38" /><circle className="ea-paper" cx="119" cy="59" r="38" /><path d="M119 36v24l18 11m-19-60v10m-10-10h20m-24 48h-8m46 0h-7m-83-20h20m-27 15h24" /><path className="ea-red" d="m155 93 17-10 13 17-17 11Z" /></>,

  "result": <><path className="ea-wash" d="M29 83Q68 5 212 14v84l-162 15Z" /><path className="ea-blue" d="m55 93 25-64 108 9-23 66Z" /><path className="ea-paper" d="m49 86 25-64 108 9-23 66Z" /><path d="m89 37 59 5m-63 9 36 4m-42 8 31 4" /><circle className="ea-red" cx="150" cy="71" r="17" /><path className="ea-light" d="m141 70 6 7 11-12" /></>,

  "quiet": <><path className="ea-wash" d="M22 71Q54 20 211 49l-17 57H23Z" /><path className="ea-blue" d="M45 74h148v35H45Z" /><path className="ea-paper" d="M66 74q0-39 31-43h47q30 0 30 43Z" /><path d="m96 61 11-6 8 6m17 0 8-6 11 6m-91 27h122M89 18l9-9 10 10m30-1 11-11 10 11" /></>,

  "before": <><path className="ea-wash" d="M13 62 76 16h136v90H24Z" /><path className="ea-blue" d="M58 29h133v72H58Z" /><path className="ea-paper" d="M50 20h133v72H50Zm0 15h133m-121-8h12m-8 22h73m-73 10h48" /><path className="ea-red" d="M66 69h59v12H66Z" /><path d="m159 87 18 23m-18-23 24 8m-24-8 3 21" /></>,

  "codes": <><path className="ea-wash" d="M29 78 85 13h114l21 74-47 26H36Z" /><Ticket x={76} y={61} angle={-17} tone="gold" /><Ticket x={122} y={47} angle={11} /><Ticket x={162} y={80} angle={-9} tone="red" /></>,

};

export default function EditorialArt({ scene, className = "", animated = false }) {
  return <ScorePlate className={"editorial-art " + className} viewBox="0 0 240 124">
    <g data-diagram-cue={animated ? "" : undefined}>
      {scenes[scene]}
    </g>

  </ScorePlate>;

}
