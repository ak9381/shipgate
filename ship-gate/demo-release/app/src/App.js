'use strict';
// One component, no JSX, so the app needs no compiler. Fictional payments summary.
const React = require('react');

function App({ payments }) {
  const rows = payments.map((p) =>
    React.createElement('li', { key: p.id }, `${p.id}: ${p.amount} ${p.currency}`)
  );
  return React.createElement(
    'main',
    null,
    React.createElement('h1', null, 'demo-payments'),
    React.createElement('p', null, `${payments.length} payments`),
    React.createElement('ul', null, rows)
  );
}

module.exports = { App };
