// Build elements from data. Every string becomes a text node, so restaurant text can never run as HTML.

export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== undefined && child !== null && child !== false));
  return node;
}

const ICONS = {
  check: "M4 12.500l5 5L20 6.500",
  stop: "M12 3l7 3v5c0 5-3 8-7 10-4-2-7-5-7-10V6zM9 9l6 6M15 9l-6 6",
  shield: "M12 3l7 3v5c0 5-3 8-7 10-4-2-7-5-7-10V6zM8.500 11.500l2.500 2.500 4.500-4.500",
  alert: "M12 4l9 16H3zM12 10v4M12 17v.100",
  chevron: "M9 6l6 6-6 6",
  friends: "M9 11a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7zM2.500 20c0-4 2.500-6 6.500-6s6.500 2 6.500 6M16 4.500a3.500 3.500 0 0 1 0 6.300M18 14.300c2.300.7 3.500 2.600 3.500 5.700",
};

export function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children.flat(Infinity).filter(Boolean));
  return node;
}

export function icon(name) {
  const node = svg("svg", { viewBox: "0 0 24 24", class: `icon ${name}`, "aria-hidden": "true" });
  node.append(svg("path", { d: ICONS[name] }));
  return node;
}

// The mark printed on every food packet in India: a green dot, or a brown triangle for meat.
export function foodMark(type) {
  const label = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" }[type];
  const node = svg("svg", { viewBox: "0 0 16 16", class: `foodmark ${type}`, role: "img", "aria-label": label });
  node.append(
    svg("rect", { x: 1, y: 1, width: 14, height: 14, rx: 2 }),
    type === "nonveg" ? svg("path", { d: "M8 4.500l4 7H4z" }) : svg("circle", { cx: 8, cy: 8, r: 3.5 }),
  );
  return node;
}

// The two questions the layout can't answer in the stylesheet.
export const onPhone = () => matchMedia("(max-width: 32rem)").matches;
export const byTouch = () => matchMedia("(pointer: coarse)").matches;
export const rupees = (amount) => `₹${amount.toLocaleString("en-IN")}`;
export const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
export const clock = (iso) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

export const DIETS = { veg: "Vegetarian", eggetarian: "Eggetarian", jain: "Jain", nonveg: "Non-vegetarian" };
export const ALLERGENS = {
  peanut: "peanuts", tree_nut: "tree nuts", dairy: "dairy", gluten: "gluten", soy: "soy", egg: "egg", shellfish: "shellfish",
};
export const allergenName = (allergen) => ALLERGENS[allergen] ?? allergen.replaceAll("_", " ");
export const list = (words) => new Intl.ListFormat("en-IN").format(words);
