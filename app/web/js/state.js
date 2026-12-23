// What every part of the page shares. The server owns all of it. This is only the latest copy.

export const state = { profile: null, cart: null, group: null };
const watchers = [];

export function update(changes) {
  Object.assign(state, changes);
  for (const watcher of watchers) watcher(state);
}

export function watch(watcher) {
  watchers.push(watcher);
}
