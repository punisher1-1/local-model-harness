import test from 'node:test';
import assert from 'node:assert/strict';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import katex from 'katex';
import {drawFormula, extractMath, remarkFormulas} from '../src/math.js';
import {storedConversation} from '../src/client.js';

const unescape = html => html.replaceAll('&quot;', '"').replaceAll('&#x27;', "'")
  .replaceAll('&gt;', '>').replaceAll('&lt;', '<').replaceAll('&amp;', '&');
const render = (text, remarkPlugins, components) => unescape(renderToStaticMarkup(
  createElement(Markdown, {remarkPlugins, skipHtml: true, components}, text)));

// The HTML of a reply, with each formula as ⟦LaTeX⟧, or ⟦⟦LaTeX⟧⟧ for a display formula.
const formula = ({tex, display}) => display ? `⟦⟦${tex}⟧⟧` : `⟦${tex}⟧`;
const html = text => render(text, [remarkGfm, remarkFormulas], {formula});
// The same reply without math support, for text that must not change.
const plain = text => render(text, [remarkGfm]);

test('all four delimiters are formulas, with their LaTeX untouched', () => {
  assert.equal(html(String.raw`So $a \equiv b \pmod{11}$ holds.`), String.raw`<p>So ⟦a \equiv b \pmod{11}⟧ holds.</p>`);
  assert.equal(html(String.raw`So \(a \equiv b \pmod{11}\) holds.`), String.raw`<p>So ⟦a \equiv b \pmod{11}⟧ holds.</p>`);
  assert.equal(html(String.raw`$$11 \mid (a - b)$$`), String.raw`<p>⟦⟦11 \mid (a - b)⟧⟧</p>`);
  assert.equal(html(String.raw`\[11 \mid (a - b)\]`), String.raw`<p>⟦⟦11 \mid (a - b)⟧⟧</p>`);
  assert.equal(html('$x$, $n$, the $n$th and $2$, **$x_1 * y_1$** and _$z$_'),
    '<p>⟦x⟧, ⟦n⟧, the ⟦n⟧th and ⟦2⟧, <strong>⟦x_1 * y_1⟧</strong> and <em>⟦z⟧</em></p>');
});

test('display formulas may span lines that Markdown would read as lists or quotes', () => {
  assert.equal(html('$$\na\n+ b\n- c\n= d\n$$'), '<p>⟦⟦a\n+ b\n- c\n= d⟧⟧</p>');
  assert.equal(html('\\[\n\\begin{aligned}\na &= b \\\\[2pt]\nc &= d\n\\end{aligned}\n\\]'),
    '<p>⟦⟦\\begin{aligned}\na &= b \\\\[2pt]\nc &= d\n\\end{aligned}⟧⟧</p>');
  assert.equal(html('1. First\n\n   $$\n   a = b\n   $$\n2. Second').match(/<li>/g).length, 2);
  assert.equal(html('> $$\n> a = b\n> + c\n> $$'), '<blockquote>\n<p>⟦⟦a = b\n+ c⟧⟧</p>\n</blockquote>');
});

test('formulas work in tables, including a bar inside one', () => {
  const table = html('| n | size |\n|---|---|\n| $n$ | $|A| = 2$ |');
  assert.match(table, /<td>⟦n⟧<\/td>\s*<td>⟦\|A\| = 2⟧<\/td>/);
});

test('money, shell text and escapes stay exactly as Markdown shows them', () => {
  for (const text of [
    'It costs $5 and $10', '$100-$200', '$5/$10', 'US$5 and US$10', '$5, then $10.', '**$5**-**$10**', 'between $5 and 10$',
    '$HOME/$USER', '$HOME/bin:$PATH', '${HOME}/${USER}', 'Set $A to $B, then $C.', '$true/$false', String.raw`C$,D$ and \\server\c$`,
    'kill $$; echo $$', '- Sushi ($$)\n- Tacos ($$)', 'Costs \\$5 and \\$10', String.raw`\[optional\] and \[1\]`, '$', '$$', '$$$',
  ]) assert.equal(html(text), plain(text), text);
  assert.equal(html('$5 for $x$ and $10 for $y$'), '<p>$5 for ⟦x⟧ and $10 for ⟦y⟧</p>');
});

test('code stays as written', () => {
  for (const text of [
    'Run `echo $x$` or `\\(a\\)`', 'Use `$HOME` and `$USER`.', '``a ` $x$`` and `$$y$$`',
    '```sh\necho $x$ $$y$$\n```', '```math\na^2\n```', '~~~\n\\[x = 1\\]\n~~~', '- item\n  ```\n  $x$\n  ```\n- next',
    '````\n```\n$x$\n```\n````', '```\n$x$ in a block still streaming', '    $$\n    a = b\n    $$', '    echo $x$',
    '[link](https://example.com/?a=$x$)',
  ]) assert.equal(html(text), plain(text), text);
  assert.equal(html('```\n$x$\n```\nthen $y$'), '<pre><code>$x$\n</code></pre>\n<p>then ⟦y⟧</p>');
});

test('an unclosed formula stays text and leaves the rest of the reply alone', () => {
  for (const text of ['So $a \\equiv', 'So $$a +', '$$\na = b', 'So \\(a + b', '\\[\na = b\n\n- one\n- two', '$$\na = b\n\n## Next\n\n- one'])
    assert.equal(html(text), plain(text), text);
  assert.equal(html('$$\na = b\n\nThen $x$.'), '<p>$$\na = b</p>\n<p>Then ⟦x⟧.</p>');
  // Every prefix of a streamed reply renders.
  const reply = '# Proof\n\nLet $a \\equiv b \\pmod{11}$.\n\n$$\n11 \\mid (a - b)\n$$\n\n- \\(k\\) costs $5\n\n```sh\necho $HOME\n```\n';
  for (let i = 0; i <= reply.length; i++) html(reply.slice(0, i));
});

test('a long reply full of unclosed openers is scanned quickly', () => {
  for (const piece of ['$', '$$ ', '`', '`` ', '\\(', '\\[a ', '$a ', '$$a\n', 'a'.repeat(50)]) {
    const start = performance.now();
    extractMath(piece.repeat(20000));
    assert.ok(performance.now() - start < 1000, JSON.stringify(piece));
  }
});

test('KaTeX draws known LaTeX, and unknown LaTeX falls back to its source', () => {
  const element = {};
  const draw = (tex, target, options) => { target.html = katex.renderToString(tex, options); };
  for (const tex of [String.raw`a \equiv b \pmod{11}`, String.raw`11 \mid (a - b)`, String.raw`\forall x \in \mathbb{Z}, \exists k : a = 11k + b`]) {
    drawFormula(element, {tex, display: false, source: `$${tex}$`}, draw);
    assert.equal(element.className, '');
    assert.ok(element.html.includes(`<annotation encoding="application/x-tex">${tex}</annotation>`));
  }
  for (const tex of [String.raw`\notacommand{x}`, String.raw`\frac{1}{`]) {
    drawFormula(element, {tex, display: true, source: `$$${tex}$$`}, draw);
    assert.equal(element.textContent, `$$${tex}$$`);
    assert.equal(element.className, 'formula-source');
  }
});

test('a saved chat keeps the original LaTeX', () => {
  const content = 'So $a \\equiv b \\pmod{11}$ and\n\n\\[11 \\mid (a - b)\\]';
  const saved = storedConversation({profile: 'school', title: 'T', revision: 1,
    messages: [{id: '1', role: 'assistant', status: 'complete', content}]});
  assert.equal(saved.messages[0].content, content);
});
