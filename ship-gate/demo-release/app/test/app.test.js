'use strict';
const test = require('node:test');
const assert = require('node:assert');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { App } = require('../src/App');

test('renders the payment count', () => {
  const html = renderToStaticMarkup(React.createElement(App, { payments: [{ id: 'a', amount: 1, currency: 'EUR' }] }));
  assert.match(html, /1 payments/);
});

test('escapes text from data', () => {
  const html = renderToStaticMarkup(React.createElement(App, { payments: [{ id: '<b>x</b>', amount: 1, currency: 'EUR' }] }));
  assert.ok(!html.includes('<b>x</b>'));
});
