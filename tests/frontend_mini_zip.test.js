// v2.6 Phase 3 · 纯前端 ZIP 协议测试：Node 生成字节流，Python zipfile 实测解压 + CRC 校验。
const fs = require('fs');
const os = require('os');
const path = require('path');
const vm = require('vm');
const assert = require('assert');
const { execFileSync } = require('child_process');

const context = { console, TextEncoder, TextDecoder, Uint8Array, Uint32Array, DataView, Date, Math };
context.globalThis = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync('templates/site/static/js/mini-zip.js', 'utf8'), context);
const miniZip = context.LEXIPRESS.miniZip;
let checks = 0;
function check(name, value) { assert(value, name); checks++; console.log('✓ ' + name); }

const encoder = new TextEncoder();
check('CRC32 matches the standard 123456789 vector', miniZip.crc32(encoder.encode('123456789')) >>> 0 === 0xCBF43926);

const binary = new Uint8Array(512);
for (let i = 0; i < binary.length; i++) binary[i] = (i * 37 + 11) & 0xFF;
const files = [
  { name: '01-of-03.png', data: binary },
  { name: '02-of-03.png', data: encoder.encode('second card payload with unicode: 精读') },
  { name: '\u5c01\u9762.png', data: new Uint8Array([0, 1, 2, 253, 254, 255]) }
];
const archive = miniZip.createZip(files);
check('ZIP uses local-header signature and STORE method', archive[0] === 0x50 && archive[1] === 0x4B && archive[2] === 0x03 && archive[3] === 0x04 && archive[8] === 0x00);

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'lp-mini-zip-'));
const zipPath = path.join(dir, 'cards.zip');
fs.writeFileSync(zipPath, Buffer.from(archive));

const python = process.env.LP_PYTHON || 'D:/software_env/anaconda3/python.exe';
const verifier = [
  'import zipfile,sys',
  'with zipfile.ZipFile(sys.argv[1]) as z:',
  '    assert z.testzip() is None, "CRC mismatch"',
  '    names = z.namelist()',
  '    assert names == ["01-of-03.png", "02-of-03.png", "\\u5c01\\u9762.png"], names',
  '    assert list(z.read("01-of-03.png")) == [(i*37+11)&255 for i in range(512)]',
  '    assert "精读".encode("utf-8") in z.read("02-of-03.png")',
  'print("PY-ZIP-OK")'
].join('\n');
const verified = execFileSync(python, ['-c', verifier, zipPath], { encoding: 'utf8' }).trim();
check('Python zipfile extracts every entry and verifies CRC32', verified === 'PY-ZIP-OK');

console.log(`\n${checks} mini zip checks passed`);
