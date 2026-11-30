export const favoritesKey = 'natalya-roulette-favorites-v1';
const subscribers = new Set();
const unavailable = 'Хранилище браузера недоступно. Избранное сохранится только до закрытия или обновления страницы.';
let ids = new Set(), warning = '', storage;

function read() {
  const raw = storage.getItem(favoritesKey);
  if (raw === null) return new Set();
  const saved = JSON.parse(raw);
  return new Set(Array.isArray(saved) ? saved.filter(id => typeof id === 'string') : []);
}

try {
  storage = window.localStorage;
  try { ids = read(); } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
  }
  const probe = favoritesKey + '-availability';
  storage.setItem(probe, '1');
  storage.removeItem(probe);
} catch {
  storage = null;
  warning = unavailable;
}

function notify() {
  for (const callback of subscribers) callback();
}

function toggle(id) {
  if (storage) {
    try { ids = read(); } catch (error) {
      if (!(error instanceof SyntaxError)) {
        storage = null;
        warning = unavailable;
      }
    }
  }
  if (!ids.delete(id)) ids.add(id);
  if (storage) {
    try { storage.setItem(favoritesKey, JSON.stringify([...ids])); }
    catch {
      storage = null;
      warning = unavailable;
    }
  }
  notify();
}

window.addEventListener('storage', event => {
  if (!storage || event.storageArea !== storage || (event.key !== favoritesKey && event.key !== null)) return;
  try { ids = read(); } catch { return; }
  notify();
});

export const favorites = {
  has: id => ids.has(id),
  get warning() { return warning; },
  toggle,
  subscribe(callback) {
    subscribers.add(callback);
    callback();
  },
};
