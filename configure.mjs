import {writeFileSync} from 'node:fs';
const raw = (process.env.RAPIDALERT_BACKEND_URL || '').trim();
if(raw) {
  const u = new URL(raw);
  if(u.protocol !== 'https:' || u.username || u.password || u.pathname !== '/' || u.search || u.hash) throw Error('RAPIDALERT_BACKEND_URL must be an HTTPS origin, without a path');
}
writeFileSync('site/config.js', 'window.RAPIDALERT_BACKEND_URL = '+JSON.stringify(raw)+';\n');
