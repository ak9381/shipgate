'use strict';
// Build: render the App to static HTML in dist/index.html.
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { App } = require('../src/App');

const payments = [
  { id: 'p-1', amount: 12, currency: 'EUR' },
  { id: 'p-2', amount: 40, currency: 'EUR' },
];
const html = '<!doctype html>' + renderToStaticMarkup(React.createElement(App, { payments }));
const out = path.join(__dirname, '..', 'dist');
fs.mkdirSync(out, { recursive: true });
fs.writeFileSync(path.join(out, 'index.html'), html + '\n');
console.log(`built dist/index.html (${html.length} bytes)`);
