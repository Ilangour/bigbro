// Shows in the terminal the QR code the BigBro app scans: address of the WebDAV receiver and its login.
// Usage, from the repository root: node app/pair.mjs <user>   (user created by infra/compose/add-user.sh)
// Without <user>: the single-user login of earlier installs (secrets/webdav-password.txt).
// The QR contains the password: show it only to your own phone.
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import qrcode from 'qrcode-terminal';
import { pairingLink } from './logic.js';

const owner = process.argv[2];
if (owner !== undefined && !/^[a-z0-9][a-z0-9_-]{0,31}$/.test(owner)) throw new Error(`Invalid user name: ${owner}`);
const credsFile = fileURLToPath(new URL(owner ? `../infra/compose/secrets/users/${owner}.txt` : '../infra/compose/secrets/webdav-password.txt', import.meta.url));
// "user: …" then "password: …" (gen-password.sh); only the value after the first ": " counts.
const [user, password] = readFileSync(credsFile, 'utf8').split('\n').filter(Boolean).map((l) => l.replace(/^[^:]*: /, '').trim());

let url = process.env.BIGBRO_URL;
if (!url) {
  // Full MagicDNS name (machine.tailnet.ts.net): the app only allows plain HTTP to *.ts.net.
  const self = JSON.parse(execFileSync('tailscale', ['status', '--json'], { encoding: 'utf8' })).Self;
  url = `http://${self.DNSName.replace(/\.$/, '')}:${process.env.WEBDAV_PORT ?? 8090}/`;
}
if (!user || !password) throw new Error(`Login not found in ${credsFile}`);
if (owner) url = url.replace(/\/?$/, `/${owner}/`); // their own folder: the only one their login may write to

qrcode.generate(pairingLink({ url, user, password }), { small: true });
console.log(`Scan this code with the phone camera (or in the app: Scanner le QR du PC). Receiver: ${url}`);
