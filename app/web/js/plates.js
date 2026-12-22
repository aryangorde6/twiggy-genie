// A picture for each of the 46 dishes on the menu, drawn from above. The dataset has no photos.
// Every plate is a vessel with a few shapes on it, on a 120 by 120 board centred at 60, 60.
import { svg } from "./dom.js";

const dot = (x, y, r, fill) => svg("circle", { cx: x, cy: y, r, fill });
const oval = (x, y, rx, ry, turn, fill) => svg("ellipse", { cx: x, cy: y, rx, ry, fill, transform: `rotate(${turn} ${x} ${y})` });
const box = (x, y, w, h, r, turn, fill) => svg("rect", { x: x - w / 2, y: y - h / 2, width: w, height: h, rx: r, fill, transform: `rotate(${turn} ${x} ${y})` });
const shape = (d, fill) => svg("path", { d, fill });
const line = (d, stroke, width) => svg("path", { d, fill: "none", stroke, "stroke-width": width, "stroke-linecap": "round", "stroke-linejoin": "round" });
const at = (x, y, turn, ...parts) => svg("g", { transform: `translate(${x} ${y}) rotate(${turn})` }, parts);
const ring = (count, radius, draw, from = 0) => Array.from({ length: count }, (_, n) => {
  const angle = from + (n / count) * 2 * Math.PI;
  return draw(60 + radius * Math.cos(angle), 60 + radius * Math.sin(angle), (angle * 180) / Math.PI, n);
});
// The same dish always looks the same: the "random" places come from a fixed sequence.
const scatter = (count, radius, draw, x = 60, y = 60) => Array.from({ length: count }, (_, n) => {
  const away = radius * Math.sqrt((n + 0.5) / count);
  const angle = n * 2.39996;
  return draw(x + away * Math.cos(angle), y + away * Math.sin(angle), (n * 67) % 180, n);
});
const pick = (colours, n) => colours[(n * 7 + (n >> 2)) % colours.length];

// Vessels
const plate = (rim = "#fff", well = "#f3eef6") => [dot(60, 60, 55, rim), dot(60, 60, 43, well), line("M20 44A43 43 0 0 1 44 20", "#ffffffd9", 3)];
const bowl = (rim, inside) => [dot(60, 60, 53, rim), dot(60, 60, 45, inside), line("M17 45A46 46 0 0 1 45 17", "#ffffff8c", 3)];
const steel = (inside) => bowl("#c6cbd6", inside);
const copper = (inside) => [...bowl("#b9622f", inside), box(5, 60, 9, 26, 4, 0, "#8f4720"), box(115, 60, 9, 26, 4, 0, "#8f4720")];
const leaf = () => [box(60, 60, 114, 84, 26, -8, "#3f9142"), line("M6 68L114 52", "#6cb55b", 3),
  line("M24 40l12 23M44 34l12 26M64 30l12 27M84 29l10 24M30 88l8-24M52 88l8-26M74 84l8-26M94 80l6-24", "#368039", 1.5)];
const paper = () => [box(60, 60, 96, 96, 8, 12, "#e9dcc0"), box(60, 60, 96, 96, 8, 4, "#fbf3df"), line("M22 30l70-6M20 40l60-5M34 98l64-5", "#eadbb8", 2)];
const small = (x, y, r, inside, rim = "#d5d9e2") => [dot(x, y, r, rim), dot(x, y, r - 3, inside)];

// Things that go on them
const herb = (x, y, turn) => at(x, y, turn, shape("M0 0c-1-6 3-9 8-9 0 6-3 9-8 9zM0 0c-6 1-9-2-10-7 6-1 9 2 10 7z", "#3c9a4b"));
const herbs = (...places) => places.map(([x, y, turn]) => herb(x, y, turn));
const grains = (colours, radius = 40, count = 95) => scatter(count, radius, (x, y, turn, n) => box(x, y, 9, 3, 1.5, turn, pick(colours, n)));
const cube = (x, y, size, turn, top, side) => [box(x + 1.5, y + 2, size, size, 3, turn, side), box(x, y, size, size, 3, turn, top)];
const cubes = (places, top, side, size = 14) => places.map(([x, y, turn]) => cube(x, y, size, turn, top, side));
const ball = (x, y, r, fill, shade) => [dot(x + 1.5, y + 2, r, shade), dot(x, y, r, fill), oval(x - r * 0.35, y - r * 0.4, r * 0.32, r * 0.18, -35, "#ffffff8c")];
const drum = (x, y, turn, meat = "#a5481c") => at(x, y, turn, box(17, 0, 16, 5, 2.5, 0, "#f6ead6"), dot(25, -2.5, 3, "#f6ead6"), dot(25, 2.5, 3, "#f6ead6"),
  shape("M13 0C8-13-17-13-17 0s25 13 30 0z", meat), line("M-10-4q6-5 12-3", "#ffffff66", 2.5));
const egg = (x, y, turn) => at(x, y, turn, oval(0, 0, 12, 9, 0, "#fff"), dot(2, 0, 5, "#f7a91b"));
const prawn = (x, y, turn) => at(x, y, turn, line("M-8 7C-15-3-8-14 2-13S15-3 9 5", "#e4573a", 9), line("M-8 7C-15-3-8-14 2-13S15-3 9 5", "#ff9a7d", 5), line("M-13-2l6 2M-6-13l3 6M5-13l-1 6M13-4l-6 2", "#e4573a", 1.8), shape("M7 3l10 1-3 9-9-4z", "#e4573a"));
const nut = (x, y, turn) => at(x, y, turn, oval(-2.5, 0, 4.5, 3.5, 0, "#d9a35f"), oval(3, 0, 4.5, 3.5, 0, "#e6b878"));
const cashew = (x, y, turn) => at(x, y, turn, line("M-4 3A6 6 0 0 1 4 3", "#f6e2b8", 5));
const chilli = (x, y, turn, colour = "#d8331f") => at(x, y, turn, shape("M-12 0C-4-7 7-5 13 2 5 6-6 6-12 0z", colour), line("M-12 0l-5-2", "#3c9a4b", 2.5));
const lemon = (x, y, turn) => at(x, y, turn, shape("M-11 0a11 11 0 0 0 22 0z", "#f7cf3a"), shape("M-8 0a8 8 0 0 0 16 0z", "#fdf0a8"), line("M0 0v7M0 0l5 5M0 0l-5 5", "#f7cf3a", 1.2));
const onions = (x, y) => [svg("circle", { cx: x, cy: y, r: 9, fill: "none", stroke: "#d9a3c4", "stroke-width": 3 }), svg("circle", { cx: x, cy: y, r: 4, fill: "none", stroke: "#ecc9dd", "stroke-width": 2 })];
const butter = (x, y) => cube(x, y, 11, 14, "#ffe99a", "#f0c94c");
const bun = (x, y, turn, w = 40, h = 30) => at(x, y, turn, box(1.5, 2.5, w, h, 12, 0, "#b9681f"), box(0, 0, w, h, 12, 0, "#e49a3c"), box(-2, -3, w - 12, h - 14, 8, 0, "#f0b25a"));
const curry = (colour, deep, light) => [dot(60, 60, 42, deep), dot(59, 58, 39, colour), light && line("M36 66c6-20 34-26 42-10 5 11-10 20-19 13-7-6 0-15 7-12", light, 4)];
const rice = { white: ["#fff", "#f7f1e2", "#efe6cf"], gold: ["#f3b52f", "#f8d06b", "#fff3d1", "#e8952a"], lemon: ["#f9d63c", "#fce787", "#f3c21f"], fried: ["#f0cf93", "#e3b56c", "#f7e2ba"], red: ["#ec7a3c", "#f39a5b", "#dc5b26"] };
const biryani = (...on) => [copper("#e39a2d"), grains(rice.gold, 41), ring(9, 30, (x, y, turn) => line(`M${x - 5} ${y}q5-5 10 0`, "#8a4a1c", 2), 0.4), on, herbs([34, 40, 20], [88, 78, 200])];
const fried = (colours, ...on) => [bowl("#3b2a45", "#e9c98d"), grains(colours, 41), scatter(16, 36, (x, y, turn, n) => box(x, y, 5.5, 5.5, 1.5, turn, pick(["#4aa651", "#ef7d2f", "#4aa651", "#d8331f"], n))), on];
const dosa = (...on) => [leaf(), at(60, 58, -14, shape("M-50 10C-52-4-46-14-34-16L36-18c12 0 18 8 16 18C50 12 42 17 32 17l-68 2c-8 0-13-3-14-9z", "#c97a24"),
  shape("M-47 6C-48-5-42-13-32-14L35-16c9 0 15 7 13 15-2 8-8 12-17 12l-66 2c-7 0-11-2-12-7z", "#eda840"), line("M-38 4L38 0M-36-6L38-9", "#d98d2c", 2)), on, small(34, 92, 13, "#f8f4e6"), small(66, 97, 13, "#d9532c")];

const DISHES = {
  "Aloo Paratha": () => [plate(), dot(56, 58, 36, "#c98a3b"), dot(55, 57, 33, "#edc07a"), scatter(15, 28, (x, y, turn, n) => oval(x, y, 3 + (n % 3), 2.5, turn, "#b87428"), 55, 57), butter(54, 54), small(94, 88, 15, "#fdfaf0")],
  "Bhel Puri": () => [paper(), scatter(75, 36, (x, y, turn, n) => box(x, y, 7, 4.5, 2.2, turn, pick(["#f6dfa9", "#fff1cb", "#e3a84a", "#f6dfa9"], n))), scatter(12, 28, (x, y, turn, n) => box(x, y, 5.5, 5.5, 1.5, turn, pick(["#d8331f", "#c25a95"], n))), nut(50, 42, 20), nut(74, 66, 80), nut(46, 74, 140), herbs([64, 48, 0], [40, 58, 70])],
  "Butter Chicken": () => [copper("#7c2f10"), curry("#ee7b2c", "#c9551a", "#ffe6c4"), drum(50, 50, 20, "#c4581f"), drum(66, 78, 200, "#c4581f"), herbs([80, 50, 10])],
  "Chettinad Chicken": () => [copper("#4a1c0c"), curry("#8c3a17", "#64250d"), drum(48, 48, 10, "#b5602c"), drum(70, 76, 215, "#b5602c"), chilli(80, 46, 60), herbs([38, 76, 40], [62, 42, 0])],
  "Chicken Kathi Roll": () => [paper(), [[46, 50], [74, 70]].map(([x, y]) => at(x, y, -38, box(0, 0, 66, 22, 11, 0, "#d9973f"), box(-1, -2, 60, 14, 7, 0, "#f0bd6d"), box(17, 0, 34, 24, 4, 0, "#fff"), box(17, 0, 34, 5, 0, 0, "#ff8f6b"), oval(-32, 0, 5, 9, 0, "#a5481c"), dot(-33, -3, 2.5, "#4aa651"), dot(-32, 4, 2.5, "#c25a95")))],
  "Chilli Paneer": () => [bowl("#3b2a45", "#7a2413"), curry("#b43a1b", "#8c2a12"), cubes([[44, 46, 10], [66, 42, 40], [80, 62, 15], [58, 66, 60], [40, 72, 30], [68, 84, 5]], "#fbe3b4", "#d8a055"), chilli(54, 54, -30, "#3c9a4b"), chilli(76, 76, 40), onions(48, 86)],
  "Chocolate Brownie": () => [plate(), cube(50, 56, 42, -10, "#5b2c17", "#36170a"), line("M34 46q10 8 20 0t14 4M36 62q9-7 18 0t14-2", "#8d4d2b", 3), scatter(5, 13, (x, y, turn) => nut(x, y, turn), 50, 55), ball(86, 76, 14, "#fff4dc", "#e6d1a5")],
  "Chole Bhature": () => [plate(), oval(46, 44, 31, 26, -20, "#c98a3b"), oval(45, 42, 28, 23, -20, "#f0bd6d"), oval(38, 34, 9, 5, -30, "#fbe0ac"), small(76, 78, 27, "#8c4a1c", "#c6cbd6"), scatter(17, 19, (x, y) => ball(x, y, 4.4, "#e0a356", "#a86a28"), 76, 78), onions(32, 86)],
  "Crab Masala": () => [copper("#7c2412"), curry("#d9532c", "#a8391a"), at(60, 62, 0, line("M-22-4l-16-10M-22 6l-18 0M-20 14l-14 10M22-4l16-10M22 6l18 0M20 14l14 10", "#e8482a", 5), line("M-16-14c-10-6-14-14-8-22M16-14c10-6 14-14 8-22", "#e8482a", 6), oval(-24, -36, 8, 6, 60, "#f2643f"), oval(24, -36, 8, 6, 120, "#f2643f"), oval(0, 4, 25, 19, 0, "#f2643f"), oval(-3, 0, 17, 10, 0, "#ff8a63"), dot(-7, -13, 3, "#2a1030"), dot(7, -13, 3, "#2a1030")), herbs([38, 86, 20], [86, 88, 90])],
  "Dabeli": () => [paper(), bun(44, 50, -14), at(44, 62, -14, box(0, 0, 38, 8, 4, 0, "#8c3a17")), bun(74, 70, 12), at(73, 82, 12, box(0, 0, 38, 8, 4, 0, "#8c3a17")), scatter(9, 12, (x, y, turn, n) => (n % 2 ? dot(x, y, 3, "#c2214b") : nut(x, y, turn)), 60, 60), scatter(6, 8, (x, y) => dot(x, y, 2.6, "#c2214b"), 88, 44)],
  "Dal Makhani": () => [copper("#3a170c"), curry("#6b3018", "#4a1d0d", "#ffeccd"), scatter(18, 34, (x, y) => dot(x, y, 2.6, "#3a170c")), butter(76, 78), herbs([42, 80, 30])],
  "Egg Biryani": () => biryani(egg(46, 50, 20), egg(74, 52, 100), egg(60, 76, 160)),
  "Egg Fried Rice": () => fried(rice.fried, scatter(9, 30, (x, y, turn) => oval(x, y, 7, 4, turn, "#ffd23f")), egg(62, 58, 30)),
  "Fish Fry": () => [plate(), [[50, 46, -16], [62, 72, -10]].map(([x, y, turn]) => at(x, y, turn, shape("M-33 0c10-16 38-17 52-3l12-9c2 7 2 16 0 23L19 3C5 17-23 16-33 0z", "#b4591b"), shape("M-29-1c10-12 33-13 46-2-12 12-36 13-46 2z", "#dc8a2f"), line("M-12-7l4 13M-1-9l4 15M9-7l3 10", "#8c4214", 2.4), dot(-23, -2, 2, "#3a170c"))), lemon(90, 86, -20), onions(30, 86)],
  "Fruit Custard": () => [bowl("#7ec4c1", "#ffe08a"), dot(60, 60, 42, "#ffe9a6"), [[44, 48], [74, 44], [60, 68]].map(([x, y]) => [dot(x, y, 9, "#fff5d6"), scatter(5, 3.5, (a, b) => dot(a, b, 1, "#8a6a2a"), x, y)]), cubes([[80, 68, 20], [44, 74, 40], [60, 40, 10]], "#ff9d3c", "#e27a16", 10), scatter(5, 24, (x, y) => ball(x, y, 5, "#7b2d6b", "#54194a")), scatter(12, 33, (x, y) => dot(x, y, 2.4, "#c2214b"))],
  "Grilled Chicken Bowl": () => [bowl("#efe9f2", "#fff"), shape("M60 60L60 16A44 44 0 0 1 98 82z", "#7cc05a"), shape("M60 60L98 82A44 44 0 0 1 22 82z", "#f3ead2"), shape("M60 60L22 82A44 44 0 0 1 60 16z", "#f39a3d"), scatter(24, 13, (x, y, turn) => box(x, y, 7, 2.6, 1.3, turn, "#fff"), 60, 87), scatter(8, 11, (x, y) => dot(x, y, 4, "#e8482a"), 82, 48), [[36, 46], [46, 56], [58, 65]].map(([x, y]) => at(x, y, -40, box(0, 0, 30, 13, 6, 0, "#c4722c"), line("M-8-4v8M0-4v8M8-4v8", "#6b3310", 2.4))), herbs([72, 30, 30])],
  "Gulab Jamun": () => [steel("#d98a2b"), dot(60, 60, 42, "#eba544"), [[46, 46], [76, 50], [54, 76], [80, 78]].map(([x, y]) => ball(x, y, 15, "#7d3413", "#54200a")), scatter(8, 24, (x, y, turn) => box(x, y, 6, 2, 1, turn, "#9ccf6a"))],
  "Hyderabadi Chicken Biryani": () => biryani(drum(48, 50, 15), drum(70, 74, 205), chilli(76, 44, 50, "#3c9a4b")),
  "Idli Sambar": () => [leaf(), [[40, 44], [70, 36], [54, 70]].map(([x, y]) => [dot(x + 1, y + 3, 18, "#d8d2c4"), dot(x, y, 18, "#fffdf6"), oval(x - 5, y - 6, 6, 3.5, -30, "#fff")]), small(88, 76, 22, "#d96c22"), scatter(7, 12, (x, y, turn, n) => box(x, y, 5, 5, 1.5, turn, pick(["#4aa651", "#f7b53a"], n)), 88, 76), small(26, 92, 12, "#f8f4e6")],
  "Jeera Rice": () => [bowl("#dcd3e2", "#fdf9ee"), grains(rice.white, 41, 110), scatter(26, 38, (x, y, turn) => box(x, y, 6, 1.8, 0.9, turn, "#7a4a22")), herbs([60, 56, 0], [70, 62, 100])],
  "Kadai Paneer": () => [copper("#5e210d"), curry("#c9501f", "#9a3512"), cubes([[46, 44, 12], [70, 46, 35], [58, 64, 5], [80, 70, 50], [42, 76, 25]], "#fff0cd", "#dfb06c"), [[56, 34, 20], [84, 54, 80], [66, 84, 10]].map(([x, y, turn]) => box(x, y, 18, 6, 3, turn, "#4aa651")), herbs([36, 58, 20])],
  "Kung Pao Chicken": () => [bowl("#3b2a45", "#5e210d"), curry("#93381a", "#6d2610"), scatter(12, 32, (x, y, turn) => cube(x, y, 12, turn, "#d98a3c", "#9c5418")), nut(48, 46, 10), nut(72, 50, 70), nut(60, 74, 130), nut(40, 66, 40), nut(80, 74, 0), chilli(62, 60, 25), chilli(44, 82, -30)],
  "Lemon Rice": () => [leaf(), scatter(100, 34, (x, y, turn, n) => box(x, y, 9, 3, 1.5, turn, pick(rice.lemon, n))), nut(50, 48, 20), nut(72, 56, 80), nut(56, 74, 140), chilli(74, 76, 30, "#3c9a4b"), herbs([42, 62, 0], [66, 42, 60]), lemon(94, 84, -10)],
  "Masala Dosa": () => dosa(scatter(6, 9, (x, y) => dot(x, y, 4, "#f7cf3a"), 24, 64)),
  "Medu Vada": () => [leaf(), [[40, 46], [72, 40], [58, 74]].map(([x, y]) => [dot(x + 1, y + 2, 17, "#9c5418"), dot(x, y, 17, "#d98a3c"), line(`M${x - 11} ${y - 5}a12 12 0 0 1 8-7`, "#f0bd6d", 3), dot(x, y, 5, "#6b3310")]), small(90, 76, 18, "#f8f4e6"), herbs([88, 76, 0])],
  "Millet Khichdi": () => [bowl("#4f7d57", "#e6b54a"), scatter(120, 41, (x, y, turn, n) => dot(x, y, 2.6, pick(["#f3cf6b", "#fbe39b", "#dca433"], n))), scatter(12, 32, (x, y, turn, n) => box(x, y, 6, 6, 1.5, turn, pick(["#4aa651", "#ef7d2f"], n))), butter(62, 58), herbs([48, 48, 0])],
  "Mutton Biryani": () => biryani([[46, 48, 20], [74, 54, 70], [56, 76, 130]].map(([x, y, turn]) => [cube(x, y, 19, turn, "#7d3a1a", "#4f210c"), dot(x + 2, y, 4.5, "#f6ead6"), dot(x + 2, y, 2, "#c98a6b")])),
  "Mysore Masala Dosa": () => dosa(at(60, 58, -14, shape("M-40-4C-20-12 14-13 40-9L38 4C12 8-20 8-38 9z", "#c8371f"), scatter(9, 10, (x, y) => dot(x, y, 3.2, "#f7cf3a"), 0, -1))),
  "Paneer Biryani": () => biryani(cubes([[46, 48, 12], [72, 46, 40], [60, 68, 5], [80, 72, 30], [42, 74, 60]], "#fff0cd", "#dfb06c"), cashew(58, 48, 0), cashew(70, 80, 120)),
  "Paneer Butter Masala": () => [copper("#7c2f10"), curry("#f08a35", "#cc5e1c", "#ffeccd"), cubes([[44, 50, 12], [74, 52, 35], [52, 78, 50], [78, 78, 5]], "#fff4dc", "#e3b878", 16), herbs([60, 40, 0])],
  "Paneer Tikka Salad": () => [bowl("#efe9f2", "#a9d67f"), scatter(18, 36, (x, y, turn, n) => oval(x, y, 13, 8, turn, pick(["#5fae48", "#86c65f", "#3f9142"], n))), cubes([[48, 50, 14], [72, 46, 40], [60, 72, 5], [82, 70, 60]], "#f39a3d", "#b8611a", 15), scatter(6, 28, (x, y) => ball(x, y, 6, "#e8482a", "#b42c14")), onions(40, 74)],
  "Pani Puri": () => [paper(), [[38, 38], [66, 32], [34, 66], [58, 60], [46, 90]].map(([x, y]) => [dot(x + 1, y + 2, 14, "#b87428"), dot(x, y, 14, "#eebc66"), oval(x, y, 7, 6, 0, "#8a4a1c"), oval(x, y + 1, 5, 4, 0, "#5c9a3a")]), small(86, 74, 22, "#4f8f35"), herbs([86, 72, 0])],
  "Pav Bhaji": () => [plate(), small(42, 52, 28, "#c9401c", "#c6cbd6"), dot(41, 51, 22, "#dd5a27"), butter(40, 48), herbs([52, 62, 30]), bun(84, 44, 10, 34, 28), bun(80, 80, -6, 34, 28), onions(44, 95)],
  "Peanut Chikki": () => [plate(), [[46, 46, -8], [76, 54, 12], [56, 80, 4]].map(([x, y, turn]) => [cube(x, y, 29, turn, "#d98a2b", "#9a5411"), scatter(7, 11, (a, b, spin) => nut(a, b, spin), x, y), line(`M${x - 9} ${y - 11}l8-1`, "#ffffff99", 2)])],
  "Prawn Curry": () => [copper("#7c2f10"), curry("#f3b04a", "#d0832a", "#fff0cd"), prawn(44, 48, -10), prawn(78, 54, 70), prawn(56, 80, 190), herbs([84, 84, 30], [62, 40, 0])],
  "Quinoa Salad": () => [bowl("#efe9f2", "#f3e6c2"), scatter(110, 40, (x, y, turn, n) => dot(x, y, 2.3, pick(["#f7ecd0", "#d9b776", "#c0563c", "#efdcae"], n))), scatter(8, 34, (x, y, turn) => oval(x, y, 10, 6, turn, "#5fae48")), scatter(6, 22, (x, y) => ball(x, y, 5.5, "#e8482a", "#b42c14")), cashew(62, 56, 20), cashew(48, 70, 100)],
  "Rasmalai": () => [bowl("#c05c8d", "#fff0c4"), dot(60, 60, 42, "#fff5d6"), [[46, 48], [76, 54], [54, 78]].map(([x, y]) => [dot(x + 1, y + 2, 16, "#e6cf8f"), dot(x, y, 16, "#fffaf0")]), scatter(12, 30, (x, y, turn, n) => box(x, y, 6, 2.5, 1.2, turn, pick(["#7fb84d", "#e07b1a"], n)))],
  "Rava Upma": () => [leaf(), scatter(110, 33, (x, y, turn, n) => dot(x, y, 2.8, pick(["#fbe6b4", "#f1d38e", "#fff3d6"], n))), scatter(10, 27, (x, y, turn, n) => box(x, y, 5.5, 5.5, 1.5, turn, pick(["#4aa651", "#ef7d2f"], n))), cashew(52, 50, 10), cashew(70, 68, 90), herbs([64, 46, 0], [46, 70, 60])],
  "Rogan Josh": () => [copper("#4a120c"), curry("#a52a1a", "#741a10"), [[46, 50, 10], [74, 52, 50], [58, 76, 30]].map(([x, y, turn]) => [cube(x, y, 20, turn, "#7a3519", "#4b1c0b"), line(`M${x - 6} ${y - 5}l7-1`, "#ffffff59", 2.5)]), herbs([62, 42, 0], [78, 78, 60])],
  "Schezwan Fried Rice": () => fried(rice.red, chilli(56, 54, 20), chilli(74, 72, -40)),
  "Sprouts Chaat": () => [bowl("#4f7d57", "#e3efc4"), scatter(34, 38, (x, y, turn) => at(x, y, turn, line("M0 0q6-6 10 0", "#fffbe8", 2.6), dot(0, 0, 3.8, "#7fae3c"))), scatter(9, 30, (x, y, turn, n) => box(x, y, 6.5, 6.5, 1.5, turn, pick(["#d8331f", "#c25a95"], n))), lemon(84, 84, -20), herbs([50, 46, 20])],
  "Vada Pav": () => [paper(), bun(58, 44, -6, 62, 38), at(58, 66, -4, box(0, 0, 60, 9, 4, 0, "#4f9d3e"), oval(0, 5, 26, 12, 0, "#d9912f"), oval(-4, 2, 17, 5, 0, "#efb14f")), at(59, 81, -4, box(0, 0, 60, 14, 7, 0, "#e49a3c")), chilli(92, 88, -30, "#3c9a4b"), scatter(7, 8, (x, y) => dot(x, y, 2.4, "#c8371f"), 26, 92)],
  "Veg Dum Biryani": () => biryani(scatter(10, 30, (x, y, turn, n) => box(x, y, 9, 9, 2, turn, pick(["#4aa651", "#ef7d2f", "#f7e9c9"], n))), cashew(56, 50, 30), cashew(70, 68, 120)),
  "Veg Hakka Noodles": () => [bowl("#3b2a45", "#c98a3b"), ["#f3c870", "#e8b04e", "#f9dc98"].map((tone, n) => line(`M${24 + n * 3} ${56 + n * 6}c10-30 34-34 46-18s-20 34-30 18 18-30 40-6-14 40-34 32-24-20-8-24 34-4 44 14`, tone, 4.5)), scatter(12, 34, (x, y, turn, n) => box(x, y, 14, 3.4, 1.7, turn, pick(["#4aa651", "#ef7d2f", "#d8331f"], n)))],
  "Veg Manchurian": () => [bowl("#3b2a45", "#4a1c0c"), curry("#7d2c14", "#571b0a"), [[44, 44], [70, 42], [84, 66], [58, 66], [36, 70], [66, 88]].map(([x, y]) => ball(x, y, 12, "#a5481c", "#6b2a0d")), scatter(14, 34, (x, y, turn) => box(x, y, 6, 2.5, 1.2, turn, "#7cc05a"))],
  "Veg Thali": () => [dot(60, 60, 57, "#aeb4c1"), dot(60, 60, 52, "#dfe3ea"), dot(48, 74, 22, "#d99e4c"), dot(47, 73, 20, "#f0c98a"), scatter(6, 14, (x, y) => dot(x, y, 2.4, "#c4853a"), 47, 73), scatter(26, 13, (x, y, turn) => box(x, y, 7, 2.6, 1.3, turn, "#fff"), 80, 78), [[30, 42, "#d9532c"], [52, 26, "#e3b02c"], [78, 28, "#4f8f35"], [96, 50, "#fdfaf0"]].map(([x, y, inside]) => small(x, y, 13, inside, "#8f96a6"))],
};
// Another menu can be loaded without breaking the page: a dish nobody drew is a covered plate.
const COVERED = () => [plate(), dot(60, 60, 38, "#c6cbd6"), dot(60, 60, 33, "#e6e9ef"), line("M36 48A27 27 0 0 1 52 34", "#fff", 5), dot(60, 60, 6, "#8f96a6")];

// "Masala Dosa (Large)" is still a masala dosa.
const plain = (name) => name.replace(/\s*\(.*\)$/, "");

export function dishPicture(name) {
  return svg("svg", { viewBox: "0 0 120 120", class: "plate", "aria-hidden": "true" }, (DISHES[plain(name)] ?? COVERED)());
}
