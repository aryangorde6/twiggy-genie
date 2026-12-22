// The sign-in cookie is httpOnly, so this code never sees a token. The browser adds the cookie by itself.

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function failure(response) {
  const data = await response.json().catch(() => ({}));
  const text = typeof data.detail === "string" ? data.detail : "Please check what you entered and try again.";
  if (response.status === 401) window.dispatchEvent(new Event("signed-out"));
  return new ApiError(response.status, data.error?.code, data.error?.message ?? text);
}

function request(path, method, body) {
  const options = { method };
  if (body) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  return fetch(`/api${path}`, options).catch(() => {
    throw new ApiError(0, "OFFLINE", "Can’t reach Twiggy. Check your connection and try again.");
  });
}

export async function api(path, { method = "GET", body } = {}) {
  const response = await request(path, method, body);
  if (!response.ok) throw await failure(response);
  return response.json();
}

// The chat reply is a server-sent event stream. EventSource can't POST, so read it by hand.
export async function* chatEvents(message, chatId) {
  const response = await request("/chat", "POST", chatId ? { message, chat_id: chatId } : { message });
  if (!response.ok) throw await failure(response);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop();
    for (const block of blocks) {
      const [event, data] = block.split("\ndata: ");
      yield { event: event.replace("event: ", ""), data: JSON.parse(data) };
    }
  }
}
