/**
 * Outbound gate for the Hermes WhatsApp bridge (knowledge-agent patch).
 *
 * Upstream's bridge exposes /send, /send-media, ... on 127.0.0.1 with no
 * authentication and no outbound allowlist: any local process, including the
 * agent's own terminal tool, could message any WhatsApp user. Hermes has no
 * approval hook for that, so this gate makes non-owner targets unreachable.
 *
 * Copied next to bridge.js by the hermes-agent unit's preStart and wired in
 * by whatsapp-bridge-outbound-gate.patch. Unit tests: outbound_gate.test.mjs.
 */

/**
 * The chat a request would act on, or null when the request names none.
 * POST routes carry `chatId` in the body; /read carries a Baileys message
 * key; GET /chat/:id carries it in the path.
 */
export function outboundTarget(req) {
  const body = req.body || {};
  if (typeof body.chatId === 'string' && body.chatId) return body.chatId;
  if (body.key && typeof body.key.remoteJid === 'string') return body.key.remoteJid;
  const m = /^\/chat\/([^/]+)$/.exec(req.path || '');
  if (m) return decodeURIComponent(m[1]);
  return null;
}

/**
 * Policy: may this request go through?
 *
 * @param {{ method: string, path: string, target: string | null }} request
 * @param {(id: string) => boolean} allowlistMatches  true for the owner's
 *   phone JID or LID (resolves LID <-> phone via the session's mapping files)
 * @returns {{ allow: boolean, reason: string }}
 */
// Target-less reads the adapter needs: inbound long-poll and health checks.
const TARGETLESS_READS = new Set(['GET /messages', 'GET /health']);

export function decideOutbound({ method, path, target }, allowlistMatches) {
  // Strict: any request naming a chat (sends, edits, typing, read receipts,
  // chat lookups) may only act on the owner's chat.
  if (target !== null) {
    return allowlistMatches(target)
      ? { allow: true, reason: 'owner chat' }
      : { allow: false, reason: `target ${target} is not the owner` };
  }
  if (TARGETLESS_READS.has(`${method} ${path}`)) {
    return { allow: true, reason: 'adapter read' };
  }
  // Fail closed: unknown routes, and writes that name no chat.
  return { allow: false, reason: `${method} ${path} names no allowed chat` };
}

export function createOutboundGate({ allowlistMatches, log = () => {} }) {
  return (req, res, next) => {
    const request = { method: req.method, path: req.path, target: outboundTarget(req) };
    let decision;
    try {
      decision = decideOutbound(request, allowlistMatches);
    } catch (err) {
      decision = { allow: false, reason: `gate error: ${err && err.message}` };
    }
    if (decision.allow) return next();
    log({ ...request, reason: decision.reason });
    return res.status(403).json({ error: `outbound gate: ${decision.reason}` });
  };
}
