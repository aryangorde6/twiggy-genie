// Genie himself. One drawing, and a mood that always comes from something that really happened:
// a tool call is running, a rule said no, a bill is waiting for your yes.
import { svg } from "./dom.js";

const FACE = "M100 33c31 0 59 23 57 61";
const WHOLE = `${FACE}-2 41-29 49-35 66-6 18 11 23 1 41-6 11-13 13-15 26h-8c-2-13-26-20-13-37 9-12 25-16 13-32-14-18-55-24-57-64-2-39 26-61 57-61z`;
const WHOLE_SHADE = `${FACE}-2 41-29 49-35 66-6 18 11 23 1 41-6 11-13 13-15 26h-3c1-15 17-19 14-36-2-14-9-20-2-35 8-18 28-27 28-62 1-30-15-52-45-61z`;
const HEAD = `${FACE}-2 34-23 47-41 53-12 4-18 12-33 11 9-6 9-12 1-17-19-9-40-19-41-47-2-39 26-61 57-61z`;
const HEAD_SHADE = `${FACE}-2 34-23 47-41 53-12 4-18 12-33 11 30-6 62-30 62-64 0-30-15-52-45-61z`;
const LEAVES = "M101 34c0-6-1-12-2-17M100 24c1-11 9-19 24-19 0 13-10 20-24 19zM99 29c-2-9-9-15-21-14 1 11 9 16 21 14z";

const path = (d, more) => svg("path", { d, ...more });
const eye = (x) => svg("g", {}, svg("ellipse", { cx: x, cy: 90, rx: 6.5, ry: 9.5 }), svg("circle", { cx: x + 2, cy: 86, r: 2.4, class: "spark" }));
const hand = (side, x, thumb) => svg("g", { class: `hand ${side}` },
  svg("circle", { cx: x, cy: 134, r: 12 }), svg("circle", { cx: x + thumb, cy: 126, r: 5.5 }));

const FACES = {
  idle: path("M88 111q12 10 24 0", { class: "lip" }),
  happy: path("M85 108h30c0 22-30 22-30 0z", { class: "open" }),
  no: path("M89 116q11-10 22 0", { class: "lip" }),
  think: path("M95 113h13", { class: "lip" }),
  listen: svg("ellipse", { cx: 100, cy: 114, rx: 6, ry: 7, class: "open" }),
};

// The whole Genie rises from a cooking pot. Next to an answer only his head is needed.
export function genie(mood = "idle", { whole = false } = {}) {
  return svg("svg", { viewBox: whole ? "0 0 200 300" : "36 0 128 160", class: `spirit ${whole ? "whole" : "head"}`, "data-mood": mood, "aria-hidden": "true" },
    whole && svg("g", { class: "pot back" },
      svg("ellipse", { cx: 157, cy: 250, rx: 13, ry: 46, class: "lid", transform: "rotate(24 157 250)" }), svg("circle", { cx: 174, cy: 256, r: 6, class: "knob" }),
      svg("ellipse", { cx: 100, cy: 224, rx: 44, ry: 10, class: "mouth" })),
    svg("g", { class: "rise" },
      path(LEAVES, { class: "leaves" }), path(whole ? WHOLE : HEAD, { class: "body" }), path(whole ? WHOLE_SHADE : HEAD_SHADE, { class: "shade" }),
      svg("g", { class: "cheeks" }, svg("ellipse", { cx: 66, cy: 108, rx: 9, ry: 6 }), svg("ellipse", { cx: 134, cy: 108, rx: 9, ry: 6 })),
      svg("g", { class: "eyes" }, eye(82), eye(118)),
      path("M74 92q8-10 16 0M110 92q8-10 16 0", { class: "arcs" }),
      path("M73 76l15-7M127 76l-15-7", { class: "brows" }),
      Object.entries(FACES).map(([name, face]) => svg("g", { class: `face ${name}` }, face.cloneNode(true))),
      whole && [hand("left", 34, 8), hand("right", 166, -8)]),
    whole && svg("g", { class: "pot" },
      path("M44 250c-14-2-16-20-2-21M156 250c14-2 16-20 2-21", { class: "handles" }),
      path("M57 230c-28 14-24 62 43 62s71-48 43-62c-14 9-72 9-86 0z", { class: "belly" }),
      path("M55 224c12 13 78 13 90 0 4 3 4 9-1 12-16 9-72 9-88 0-5-3-5-9-1-12z", { class: "rim" }),
      path("M54 252c0 14 8 22 20 27", { class: "glint" })));
}

export function setMood(node, mood) {
  node?.setAttribute("data-mood", mood);
}
