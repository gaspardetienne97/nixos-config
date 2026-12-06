// Run: node --test modules/knowledge-agent/whatsapp-bridge/outbound_gate.test.mjs
// Also run by the bridge package's checkPhase (whatsapp-bridge/package.nix).
import test from 'node:test';
import assert from 'node:assert/strict';

import { createOutboundGate, decideOutbound, outboundTarget } from './outbound_gate.js';

const OWNER = '15550001111@s.whatsapp.net';
const OWNER_LID = '98765432101234@lid';
const STRANGER = '15559998888@s.whatsapp.net';
const GROUP = '120363001234567890@g.us';
const owner = (id) => id === OWNER || id === OWNER_LID;

const decide = (method, path, target) => decideOutbound({ method, path, target }, owner);

test('owner can receive every outbound kind', () => {
  for (const path of ['/send', '/send-media', '/send-poll', '/send-location', '/edit']) {
    assert.equal(decide('POST', path, OWNER).allow, true, path);
  }
  assert.equal(decide('POST', '/send', OWNER_LID).allow, true, 'LID form of the owner');
});

test('strangers, groups and broadcasts are unreachable', () => {
  for (const target of [STRANGER, GROUP, 'status@broadcast', '']) {
    assert.equal(decide('POST', '/send', target).allow, false, target);
    assert.equal(decide('POST', '/send-media', target).allow, false, target);
  }
});

test('a POST that names no chat fails closed', () => {
  assert.equal(decide('POST', '/send', null).allow, false);
  assert.equal(decide('POST', '/some-future-route', null).allow, false);
});

test('the adapter can still poll and health-check', () => {
  assert.equal(decide('GET', '/messages', null).allow, true);
  assert.equal(decide('GET', '/health', null).allow, true);
});

test('outboundTarget reads body, message key and path', () => {
  assert.equal(outboundTarget({ body: { chatId: OWNER }, path: '/send' }), OWNER);
  assert.equal(outboundTarget({ body: { key: { remoteJid: STRANGER } }, path: '/read' }), STRANGER);
  assert.equal(outboundTarget({ body: {}, path: `/chat/${encodeURIComponent(GROUP)}` }), GROUP);
  assert.equal(outboundTarget({ body: {}, path: '/health' }), null);
});

test('middleware answers 403 and never calls next on a denied send', () => {
  const logged = [];
  const gate = createOutboundGate({ allowlistMatches: owner, log: (e) => logged.push(e) });
  let status = 0;
  let nextCalled = false;
  const res = { status(s) { status = s; return this; }, json() { return this; } };
  gate({ method: 'POST', path: '/send', body: { chatId: STRANGER } }, res, () => { nextCalled = true; });
  assert.equal(status, 403);
  assert.equal(nextCalled, false);
  assert.equal(logged.length, 1);
});
