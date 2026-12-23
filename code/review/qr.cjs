// Use the QR encoder already installed with Ant Design. The QR contains the URL only.
const { QrCode, Ecc } = require('../frontend/node_modules/@rc-component/qrcode/lib/libs/qrcodegen.js');
const { crc32, deflateSync } = require('node:zlib');
const fs = require('node:fs');
const [origin, filename] = process.argv.slice(2);
if (!/^https:\/\/[a-z0-9-]+\.trycloudflare\.com$/.test(origin)) throw new Error('Invalid review URL');
const qr = QrCode.encodeText(origin, Ecc.MEDIUM);
const scale = 10, width = (qr.size + 8) * scale;
const bitmap = Buffer.alloc((width + 1) * width, 255);
for (let y = 0; y < width; ++y) {
  const start = y * (width + 1);
  bitmap[start] = 0;
  for (let x = 0; x < width; ++x) {
    if (qr.getModule(Math.floor(x / scale) - 4, Math.floor(y / scale) - 4))
      bitmap[start + x + 1] = 12;
  }
}
function chunk(key, bytes) {
  const b = Buffer.alloc(12 + bytes.length);
  b.writeUInt32BE(bytes.length); b.write(key, 4); bytes.copy(b, 8);
  b.writeUInt32BE(crc32(b.subarray(4, b.length - 4)), b.length - 4);
  return b;
}
const head = Buffer.alloc(13);
head.writeUInt32BE(width); head.writeUInt32BE(width, 4); head[8] = 8;
fs.writeFileSync(filename, Buffer.concat([
  Buffer.from('89504e470d0a1a0a', 'hex'), chunk('IHDR', head),
  chunk('IDAT', deflateSync(bitmap)), chunk('IEND', Buffer.alloc(0)),
]));
