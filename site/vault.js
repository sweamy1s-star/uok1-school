// Only ciphertext is persisted. Keep the key in memory until logout.
const storageKey = "uok1.lessons.v1";
const encoder = new TextEncoder();
const random = size => crypto.getRandomValues(new Uint8Array(size));
const decode = str => Uint8Array.from(atob(str), char => char.charCodeAt(0));
function encode(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

export function snapshot() {
  return localStorage.getItem(storageKey);
}

async function derive(password, salt) {
  const base = await crypto.subtle.importKey("raw", encoder.encode(password), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey(
    {name: "PBKDF2", salt, iterations: 600000, hash: "SHA-256"},
    base, {name: "AES-GCM", length: 256}, false, ["encrypt", "decrypt"]
  );
}

export async function openVault(password, source, validate) {
  let records = [];
  let salt = random(16);
  let key;
  const original = snapshot();
  if (source !== null) {
    try {
      const data = JSON.parse(source);
      if (data.version !== 1) throw Error();
      salt = decode(data.salt);
      if (salt.length !== 16) throw Error();
      key = await derive(password, salt);
      const clear = await crypto.subtle.decrypt(
        {name: "AES-GCM", iv: decode(data.iv)}, key, decode(data.ciphertext)
      );
      records = JSON.parse(new TextDecoder().decode(clear));
      if (!Array.isArray(records) || !records.every(validate)) throw Error();
    } catch {
      throw Error("Неверный пароль или повреждённая копия.");
    }
  } else {
    key = await derive(password, salt);
  }
  let current = original;
  return {
    get records() { return records; },
    async save(next) {
      const iv = random(12);
      const encrypted = await crypto.subtle.encrypt(
        {name: "AES-GCM", iv}, key, encoder.encode(JSON.stringify(next))
      );
      const text = JSON.stringify({
        version: 1, salt: encode(salt), iv: encode(iv),
        ciphertext: encode(new Uint8Array(encrypted))
      });
      if (current !== snapshot()) throw Error("Кабинет изменён в другой вкладке. Войдите заново.");
      localStorage.setItem(storageKey, text);
      records = next;
      current = text;
    }
  };
}
