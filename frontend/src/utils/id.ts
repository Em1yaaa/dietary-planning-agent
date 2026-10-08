function formatUuidV4(bytes: Uint8Array): string {
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;

  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function createId(): string {
  const webCrypto = globalThis.crypto;

  if (webCrypto && typeof webCrypto.randomUUID === "function") {
    try {
      return webCrypto.randomUUID();
    } catch {
      // Some browsers expose randomUUID but reject it outside a secure context.
    }
  }

  if (webCrypto && typeof webCrypto.getRandomValues === "function") {
    try {
      const bytes = new Uint8Array(16);
      webCrypto.getRandomValues(bytes);
      return formatUuidV4(bytes);
    } catch {
      // Continue to the last-resort timestamp and Math.random fallback.
    }
  }

  const timestampHex = Date.now().toString(16).padStart(12, "0");
  const randomHex = `${Math.random().toString(16).slice(2)}${Math.random().toString(16).slice(2)}`;
  const fallbackBytes = new Uint8Array(16);
  const fallbackHex = `${timestampHex}${randomHex}`.padEnd(32, "0").slice(0, 32);

  for (let index = 0; index < fallbackBytes.length; index += 1) {
    fallbackBytes[index] = Number.parseInt(fallbackHex.slice(index * 2, index * 2 + 2), 16);
  }
  return formatUuidV4(fallbackBytes);
}
