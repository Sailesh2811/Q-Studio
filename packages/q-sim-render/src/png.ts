/**
 * A small, dependency-free PNG encoder for the CPU reference: indexed colour
 * (1-bit when the image has only paper and ink, else 8-bit), zlib "stored"
 * blocks (no compression), so the same tones and palette always give the same
 * bytes (golden images are compared byte for byte).
 */

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();

export function crc32(
  bytes: Uint8Array,
  start = 0,
  end = bytes.length,
): number {
  let c = 0xffffffff;
  for (let i = start; i < end; i++)
    c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function adler32(bytes: Uint8Array): number {
  let a = 1;
  let b = 0;
  for (let i = 0; i < bytes.length; i++) {
    a = (a + bytes[i]) % 65521;
    b = (b + a) % 65521;
  }
  return ((b << 16) | a) >>> 0;
}

function zlibStored(data: Uint8Array): Uint8Array {
  const blocks = Math.max(1, Math.ceil(data.length / 65535));
  const out = new Uint8Array(2 + data.length + blocks * 5 + 4);
  out[0] = 0x78;
  out[1] = 0x01;
  let o = 2;
  for (let k = 0; k < blocks; k++) {
    const start = k * 65535;
    const len = Math.min(65535, data.length - start);
    out[o++] = k === blocks - 1 ? 1 : 0;
    out[o++] = len & 0xff;
    out[o++] = len >>> 8;
    out[o++] = ~len & 0xff;
    out[o++] = (~len >>> 8) & 0xff;
    out.set(data.subarray(start, start + len), o);
    o += len;
  }
  const ad = adler32(data);
  out[o++] = ad >>> 24;
  out[o++] = (ad >>> 16) & 0xff;
  out[o++] = (ad >>> 8) & 0xff;
  out[o++] = ad & 0xff;
  return out;
}

function chunk(type: string, data: Uint8Array): Uint8Array {
  const out = new Uint8Array(12 + data.length);
  const dv = new DataView(out.buffer);
  dv.setUint32(0, data.length);
  for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i);
  out.set(data, 8);
  dv.setUint32(8 + data.length, crc32(out, 4, 8 + data.length));
  return out;
}

const latin1 = (s: string) =>
  Uint8Array.from(s, (ch) => {
    const c = ch.charCodeAt(0);
    return c < 256 ? c : 63; // "?" for characters tEXt cannot hold
  });

/**
 * Encode tones (0 paper .. 255 ink, row-major) with a tone -> RGBA LUT
 * (`toneLut`) as an indexed PNG. `text` becomes tEXt chunks (keys in Latin-1).
 */
export function encodePng(
  width: number,
  height: number,
  tones: Uint8Array,
  lut: Uint8Array,
  text: Record<string, string> = {},
): Uint8Array {
  if (tones.length !== width * height)
    throw new Error("tones do not match the size");
  const twoTone = tones.every((t) => t === 0 || t === 255);
  const depth = twoTone ? 1 : 8;
  const ihdr = new Uint8Array(13);
  const dv = new DataView(ihdr.buffer);
  dv.setUint32(0, width);
  dv.setUint32(4, height);
  ihdr[8] = depth;
  ihdr[9] = 3; // indexed colour
  const entries = twoTone ? [0, 255] : Array.from({ length: 256 }, (_, k) => k);
  const plte = new Uint8Array(entries.length * 3);
  entries.forEach((t, k) => plte.set(lut.subarray(t * 4, t * 4 + 3), k * 3));
  const stride = twoTone ? Math.ceil(width / 8) : width;
  const raw = new Uint8Array(height * (1 + stride));
  for (let y = 0; y < height; y++) {
    const row = y * (1 + stride);
    for (let x = 0; x < width; x++) {
      const t = tones[y * width + x];
      if (twoTone) {
        if (t === 255) raw[row + 1 + (x >> 3)] |= 0x80 >> (x & 7);
      } else raw[row + 1 + x] = t;
    }
  }
  const parts = [
    new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk("IHDR", ihdr),
    chunk("PLTE", plte),
  ];
  for (const [k, v] of Object.entries(text)) {
    const key = latin1(k.slice(0, 79));
    const val = latin1(v);
    const body = new Uint8Array(key.length + 1 + val.length);
    body.set(key, 0);
    body.set(val, key.length + 1);
    parts.push(chunk("tEXt", body));
  }
  parts.push(chunk("IDAT", zlibStored(raw)), chunk("IEND", new Uint8Array(0)));
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}
