// What Genie says aloud. Prices, totals and minutes come from the server's data, never from the model's sentence.
import { allergenName, list } from "./dom.js";

// The question that ends a bill. If the microphone ever caught it, no part of it may count as a yes.
// tests/test_voice.py checks that with the server's own rule.
const QUESTIONS = {
  en: { bill: "Do you want me to order this?", again: "Do you still want this?" },
  hi: { bill: "क्या यह ऑर्डर करना है?", again: "क्या अब भी यह चाहिए?" },
};

const PLACES = { en: ["First", "Second", "Third"], hi: ["पहला", "दूसरा", "तीसरा"] };

const WORDS = {
  en: {
    money: (amount) => `${amount} rupees`,
    dish: (place, dish) => `${place ? `${place}, ` : ""}${dish.name} from ${dish.restaurant_name}, ${dish.price} rupees, in ${dish.eta_minutes} minutes.`,
    bill: (items, bill) => `${items}. ${bill.total} rupees in total, to ${bill.deliver_to}, in about ${bill.eta_minutes} minutes.`,
    unknown: (names) => `I can’t check ${names} against the menu.`,
    friends: "One of your friends’ dishes comes with a warning. Please read it on the bill.",
    twice: "This one needs two confirmations, because of its price.",
    again: (bill) => `This order is ${bill.reason}, so I am asking twice. The total is ${bill.total} rupees.`,
    placed: (order) => `Your order from ${order.restaurant_name} is in. About ${order.minutes_left} minutes to go.`,
  },
  hi: {
    money: (amount) => `${amount} रुपये`,
    dish: (place, dish) => `${place ? `${place}, ` : ""}${dish.name}, ${dish.restaurant_name} से, ${dish.price} रुपये, ${dish.eta_minutes} मिनट में।`,
    bill: (items, bill) => `${items}। कुल ${bill.total} रुपये। ${bill.deliver_to} पर लगभग ${bill.eta_minutes} मिनट में।`,
    unknown: (names) => `मेन्यू से ${names} की जाँच नहीं हो सकती।`,
    friends: "आपके दोस्तों की एक डिश के साथ एक चेतावनी है। कृपया बिल पर पढ़ें।",
    twice: "इसकी कीमत की वजह से मैं दो बार पूछूँगा।",
    again: (bill) => `यह ऑर्डर ${bill.total} रुपये का है, इसलिए मैं दोबारा पूछ रहा हूँ।`,
    placed: (order) => `${order.restaurant_name} को आपका ऑर्डर मिल गया है। लगभग ${order.minutes_left} मिनट लगेंगे।`,
  },
};

// "Masala Dosa (Large)" is said as "Large Masala Dosa".
const plainName = (name) => name.replace(/^(.+?) \((.+)\)$/, (_, dish, size) => (size === "Regular" ? dish : `${size} ${dish}`));
// On the screen a bill ends in "Say yes to confirm". Aloud, that would put a yes next to an open microphone.
const YES = /\b(?:yes|haa?n)\b|हा[ँं]/i;
const withoutYes = (sentence) => sentence.replace(/^\s*(?:yes|haa?n|हा[ँं])\b[,.!]?\s*/i, "");

function billAloud(bill, words, questions) {
  if (bill.status === "needs_second_confirmation") return [words.again(bill), questions.again];
  const { checks, cart } = bill;
  const items = cart.items.map((item) => `${item.quantity} ${plainName(item.name)}`);
  return [
    words.bill(list(items), bill),
    checks.unknown_allergens.length && words.unknown(list(checks.unknown_allergens.map(allergenName))),
    // Friends' names are not said, because some, like Han, sound like a yes.
    checks.notes?.length && words.friends,
    (checks.over_budget || checks.above_2000) && words.twice,
    questions.bill,
  ];
}

// One short sentence per entry, so a long answer can be stopped between them.
export function aloud(tongue, { reply, dishes, bill, order }) {
  const language = tongue.startsWith("hi") ? "hi" : "en";
  const words = WORDS[language];
  let sentences = reply.replace(/₹\s?([\d,]+)/g, (_, amount) => words.money(amount.replaceAll(",", "")))
    .replace(/([.!?।])\s+/g, "$1\n").split("\n");
  if (bill) sentences = [...sentences.map(withoutYes).filter((sentence) => !YES.test(sentence)), ...billAloud(bill, words, QUESTIONS[language])];
  else dishes.forEach((dish, n) => sentences.push(words.dish(dishes.length > 1 && PLACES[language][n], { ...dish, name: plainName(dish.name) })));
  if (order && !reply) sentences.push(words.placed(order));
  return sentences.filter((sentence) => sentence && sentence.trim());
}
