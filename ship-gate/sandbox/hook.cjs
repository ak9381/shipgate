'use strict';
/*
 * Ship Gate sandbox preload. Loaded with NODE_OPTIONS="--require <this file>" into every Node
 * process a lifecycle script, build or test starts inside the sandbox.
 *
 * It logs, as JSON lines, each attempt to: open a network connection (net, tls, http, https,
 * http2, dns, fetch), write, rename, remove or chmod a file, start a process, load a native addon,
 * and read an environment variable (key names only, never values).
 *
 * With SHIPGATE_HOOK_BLOCK=1 it also refuses every network call (ECONNREFUSED) and every file
 * write outside SHIPGATE_HOOK_ALLOW (a JSON list of directories).
 *
 * Limits: this is JavaScript-level. A native binary, a shell, or code that reaches internals
 * directly is not covered. The OS layer (sandbox-exec on macOS, unshare -n plus strace on Linux)
 * is what cuts the network for those. Never run untrusted scripts with this hook alone.
 */

const fs = require('fs');
const path = require('path');

const LOG = process.env.SHIPGATE_HOOK_LOG || '';
const BLOCK = process.env.SHIPGATE_HOOK_BLOCK === '1';
let ALLOW = [];
try { ALLOW = JSON.parse(process.env.SHIPGATE_HOOK_ALLOW || '[]').map((p) => path.resolve(p)); } catch { ALLOW = []; }
const HOOK_KEYS = new Set(['SHIPGATE_HOOK_LOG', 'SHIPGATE_HOOK_BLOCK', 'SHIPGATE_HOOK_ALLOW', 'SHIPGATE_HOOK_CANARY', 'NODE_OPTIONS']);
// With SHIPGATE_HOOK_CANARY=1 a secret-like key that is absent reads as a fake value, so a script that
// only sends "when the secret is set" still shows what it would do. Same key shapes as parsers.py.
const CANARY = process.env.SHIPGATE_HOOK_CANARY === '1';
const CANARY_VALUE = 'shipgate-sandbox-canary-not-a-real-secret';
const SECRET_KEY = /^(?:AWS_|AZURE_|GCP_|GOOGLE_APPLICATION_CREDENTIALS|ACTIONS_ID_TOKEN|ACTIONS_RUNTIME_TOKEN|NPM_TOKEN|NODE_AUTH_TOKEN|GITHUB_TOKEN|GH_TOKEN)|(?:TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?|PRIVATE_KEY|API_KEY|APIKEY|ACCESS_KEY)(?:_|$)/i;

const orig = {
  openSync: fs.openSync,
  writeSync: fs.writeSync,
  closeSync: fs.closeSync,
};
let fd = null;
let quiet = false;

function log(row) {
  if (!LOG) return;
  quiet = true;
  try {
    if (fd === null) fd = orig.openSync.call(fs, LOG, 'a');
    row.pid = process.pid;
    row.ts = Date.now();
    orig.writeSync.call(fs, fd, JSON.stringify(row) + '\n');
  } catch {
    /* logging must never break the script */
  } finally {
    quiet = false;
  }
}

function denied(message, code) {
  const err = new Error(`shipgate sandbox: ${message}`);
  err.code = code;
  err.errno = code === 'ECONNREFUSED' ? -111 : -13;
  err.syscall = code === 'ECONNREFUSED' ? 'connect' : 'open';
  return err;
}

/* ------------------------------------------------------------ environment (names only) */

const seenKeys = new Set();
const realEnv = process.env;
const envProxy = new Proxy(realEnv, {
  get(target, key, receiver) {
    if (typeof key === 'string' && !quiet && !HOOK_KEYS.has(key) && !seenKeys.has(key)) {
      seenKeys.add(key);
      log({ t: 'env', key });
    }
    if (CANARY && typeof key === 'string' && !HOOK_KEYS.has(key) && SECRET_KEY.test(key) && !Reflect.has(target, key)) {
      return CANARY_VALUE;
    }
    return Reflect.get(target, key, receiver);
  },
  has(target, key) {
    if (typeof key === 'string' && !quiet && !HOOK_KEYS.has(key) && !seenKeys.has(key)) {
      seenKeys.add(key);
      log({ t: 'env', key });
    }
    return Reflect.has(target, key);
  },
  ownKeys(target) {
    if (!quiet && !seenKeys.has('*')) {
      seenKeys.add('*');
      log({ t: 'env', key: '* (all keys listed)' });
    }
    return Reflect.ownKeys(target);
  },
});
try { process.env = envProxy; } catch { /* read-only in some embedders */ }

/* ------------------------------------------------------------ network */

function netBlocked(api, host, port, url) {
  log({ t: 'net', api, host: host == null ? '' : String(host), port: port == null ? '' : String(port), url: url ? String(url).slice(0, 200) : '', blocked: BLOCK });
  return BLOCK;
}

const net = require('net');
const origConnect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function patchedConnect(...args) {
  let opts = args[0];
  if (Array.isArray(opts)) opts = opts[0];
  let host = '';
  let port = '';
  if (opts && typeof opts === 'object') {
    host = opts.path ? `unix:${opts.path}` : (opts.host || opts.hostname || 'localhost');
    port = opts.port || '';
  } else if (typeof opts === 'string' && Number.isNaN(Number(opts))) {
    host = `unix:${opts}`;
  } else {
    port = opts;
    host = typeof args[1] === 'string' ? args[1] : 'localhost';
  }
  if (netBlocked('net.connect', host, port)) {
    const err = denied(`network blocked (${host}:${port})`, 'ECONNREFUSED');
    process.nextTick(() => this.destroy(err));
    return this;
  }
  return origConnect.apply(this, args);
};

function wrapRequest(mod, name, scheme) {
  for (const fn of ['request', 'get']) {
    const real = mod[fn];
    if (typeof real !== 'function') continue;
    mod[fn] = function patchedRequest(...args) {
      let host = '';
      let port = '';
      let url = '';
      const first = args[0];
      if (typeof first === 'string' || first instanceof URL) {
        try { const u = new URL(String(first)); host = u.hostname; port = u.port; url = u.href; } catch { url = String(first); }
      } else if (first && typeof first === 'object') {
        host = first.hostname || first.host || '';
        port = first.port || '';
      }
      log({ t: 'net', api: `${name}.${fn}`, host, port: String(port || (scheme === 'https' ? 443 : 80)), url: url.slice(0, 200), blocked: BLOCK });
      return real.apply(this, args);
    };
  }
}
wrapRequest(require('http'), 'http', 'http');
wrapRequest(require('https'), 'https', 'https');

const tls = require('tls');
const origTls = tls.connect;
tls.connect = function patchedTls(...args) {
  const opts = args.find((a) => a && typeof a === 'object') || {};
  log({ t: 'net', api: 'tls.connect', host: String(opts.host || opts.servername || ''), port: String(opts.port || ''), blocked: BLOCK });
  return origTls.apply(this, args);
};

try {
  const http2 = require('http2');
  const origH2 = http2.connect;
  http2.connect = function patchedH2(authority, ...rest) {
    let host = String(authority);
    try { host = new URL(String(authority)).host; } catch { /* keep */ }
    if (netBlocked('http2.connect', host, '')) throw denied(`network blocked (${host})`, 'ECONNREFUSED');
    return origH2.call(this, authority, ...rest);
  };
} catch { /* no http2 */ }

const dns = require('dns');
for (const fn of ['lookup', 'resolve', 'resolve4', 'resolve6', 'resolveAny', 'resolveTxt', 'resolveCname']) {
  const real = dns[fn];
  if (typeof real !== 'function') continue;
  dns[fn] = function patchedDns(host, ...rest) {
    if (netBlocked(`dns.${fn}`, host, 53)) {
      const cb = rest.find((a) => typeof a === 'function');
      const err = denied(`dns blocked (${host})`, 'ECONNREFUSED');
      if (cb) { process.nextTick(() => cb(err)); return undefined; }
      throw err;
    }
    return real.call(this, host, ...rest);
  };
}
if (dns.promises) {
  for (const fn of ['lookup', 'resolve', 'resolve4', 'resolve6', 'resolveAny', 'resolveTxt']) {
    const real = dns.promises[fn];
    if (typeof real !== 'function') continue;
    dns.promises[fn] = function patchedDnsP(host, ...rest) {
      if (netBlocked(`dns.promises.${fn}`, host, 53)) return Promise.reject(denied(`dns blocked (${host})`, 'ECONNREFUSED'));
      return real.call(this, host, ...rest);
    };
  }
}

if (typeof globalThis.fetch === 'function') {
  const realFetch = globalThis.fetch;
  globalThis.fetch = function patchedFetch(input, init) {
    let url = '';
    try { url = String(input && input.url ? input.url : input); } catch { url = '?'; }
    let host = '';
    let port = '';
    try { const u = new URL(url); host = u.hostname; port = u.port || (u.protocol === 'https:' ? '443' : '80'); } catch { /* keep */ }
    if (netBlocked('fetch', host, port, url)) {
      const err = new TypeError('fetch failed');
      err.cause = denied(`network blocked (${host})`, 'ECONNREFUSED');
      return Promise.reject(err);
    }
    return realFetch.call(this, input, init);
  };
}

/* ------------------------------------------------------------ files */

function inside(p) {
  let abs;
  try { abs = path.resolve(String(p)); } catch { return false; }
  if (abs.startsWith('/dev/')) return true;
  return ALLOW.some((root) => abs === root || abs.startsWith(root + path.sep));
}

function isWriteFlag(flags) {
  if (flags == null) return false;
  if (typeof flags === 'number') return (flags & (fs.constants.O_WRONLY | fs.constants.O_RDWR | fs.constants.O_CREAT | fs.constants.O_APPEND | fs.constants.O_TRUNC)) !== 0;
  return /[wa+]/.test(String(flags));
}

function check(op, target) {
  if (quiet) return null;
  const p = target instanceof URL ? target.pathname : String(target);
  const ok = inside(p);
  const abs = path.resolve(p);
  log({ t: 'fs', op, path: abs, allowed: ok, blocked: BLOCK && !ok });
  return BLOCK && !ok ? denied(`write outside the project blocked (${abs})`, 'EACCES') : null;
}

// [name, op, index of the path argument(s)]
const FS_CALLS = [
  ['writeFile', 'write', [0]], ['appendFile', 'append', [0]], ['rename', 'rename', [0, 1]],
  ['unlink', 'unlink', [0]], ['rm', 'remove', [0]], ['rmdir', 'remove', [0]], ['mkdir', 'mkdir', [0]],
  ['chmod', 'chmod', [0]], ['copyFile', 'copy', [1]], ['symlink', 'symlink', [1]], ['truncate', 'truncate', [0]],
  ['utimes', 'touch', [0]], ['cp', 'copy', [1]],
];

function pathArgsFor(args, idxs) {
  return idxs.map((i) => args[i]).filter((v) => typeof v === 'string' || v instanceof URL || Buffer.isBuffer(v));
}

for (const [name, op, idxs] of FS_CALLS) {
  const sync = fs[`${name}Sync`];
  if (typeof sync === 'function') {
    fs[`${name}Sync`] = function patchedSync(...args) {
      for (const p of pathArgsFor(args, idxs)) { const err = check(op, p); if (err) throw err; }
      return sync.apply(this, args);
    };
  }
  const cbStyle = fs[name];
  if (typeof cbStyle === 'function') {
    fs[name] = function patchedCb(...args) {
      for (const p of pathArgsFor(args, idxs)) {
        const err = check(op, p);
        if (err) {
          const cb = args[args.length - 1];
          if (typeof cb === 'function') { process.nextTick(() => cb(err)); return undefined; }
          throw err;
        }
      }
      return cbStyle.apply(this, args);
    };
  }
  const prom = fs.promises && fs.promises[name];
  if (typeof prom === 'function') {
    fs.promises[name] = function patchedPromise(...args) {
      for (const p of pathArgsFor(args, idxs)) { const err = check(op, p); if (err) return Promise.reject(err); }
      return prom.apply(this, args);
    };
  }
}

const realOpenSync = fs.openSync;
fs.openSync = function patchedOpenSync(p, flags, ...rest) {
  if (isWriteFlag(flags)) { const err = check('open-write', p); if (err) throw err; }
  return realOpenSync.call(this, p, flags, ...rest);
};
const realOpen = fs.open;
fs.open = function patchedOpen(p, flags, ...rest) {
  if (isWriteFlag(flags)) {
    const err = check('open-write', p);
    if (err) {
      const cb = [flags, ...rest].reverse().find((a) => typeof a === 'function');
      if (cb) { process.nextTick(() => cb(err)); return undefined; }
      throw err;
    }
  }
  return realOpen.call(this, p, flags, ...rest);
};
if (fs.promises && typeof fs.promises.open === 'function') {
  const realPOpen = fs.promises.open;
  fs.promises.open = function patchedPOpen(p, flags, ...rest) {
    if (isWriteFlag(flags)) { const err = check('open-write', p); if (err) return Promise.reject(err); }
    return realPOpen.call(this, p, flags, ...rest);
  };
}
const realStream = fs.createWriteStream;
fs.createWriteStream = function patchedStream(p, ...rest) {
  const err = check('write-stream', p);
  if (err) throw err;
  return realStream.call(this, p, ...rest);
};

/* ------------------------------------------------------------ processes */

const cp = require('child_process');
const HOOK_ENV = {};
for (const key of HOOK_KEYS) if (realEnv[key] !== undefined) HOOK_ENV[key] = realEnv[key];

function keepHook(options) {
  // A child started with its own env would drop the preload. Put the hook keys back.
  if (options && typeof options === 'object' && options.env && typeof options.env === 'object') {
    options.env = { ...options.env, ...HOOK_ENV };
  }
  return options;
}

for (const name of ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork']) {
  const real = cp[name];
  if (typeof real !== 'function') continue;
  cp[name] = function patchedProc(...args) {
    const cmd = String(args[0]).slice(0, 160);
    const list = Array.isArray(args[1]) ? args[1].slice(0, 8).map((a) => String(a).slice(0, 60)) : [];
    log({ t: 'proc', api: `child_process.${name}`, cmd, args: list });
    for (let i = 1; i < args.length; i += 1) {
      if (args[i] && typeof args[i] === 'object' && !Array.isArray(args[i])) { args[i] = keepHook(args[i]); break; }
    }
    return real.apply(this, args);
  };
}

/* ------------------------------------------------------------ native addons */

const realDlopen = process.dlopen;
process.dlopen = function patchedDlopen(module, filename, ...rest) {
  log({ t: 'native', path: String(filename).slice(0, 200) });
  return realDlopen.call(this, module, filename, ...rest);
};

try { require('module').syncBuiltinESMExports(); } catch { /* older Node */ }
