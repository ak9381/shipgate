'use strict';
// FICTIONAL fixture code with patterns the React check should flag.
function renderBanner(el, html) {
  el.innerHTML = html;
}
function Banner(props) {
  return { type: 'div', props: { dangerouslySetInnerHTML: { __html: props.html } } };
}
function run(code) {
  return new Function(code)();
}
const help = 'javascript:void(0)';
module.exports = { renderBanner, Banner, run, help };
