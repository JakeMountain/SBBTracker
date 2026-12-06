// POST /api/v1/upload: store one gzip-compressed part of a shared log.
const MAX_PART = 1_500_000;           // D1 rows top out at 2 MB
const PER_IP_DAY = { count: 300, bytes: 150_000_000 };
const ALL_DAY_BYTES = 1_500_000_000;  // keeps a flood from filling the free tier
const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const TOKEN = /^[\w.+-]{1,80}$/;

const reply = (status, body) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

async function sha256(text) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

export async function onRequestPost({ request, env }) {
  const h = request.headers;
  const kind = h.get('x-kind');
  const clientId = h.get('x-client-id') || '';
  const ref = h.get('x-ref') || '';
  const name = h.get('x-name') || '';
  const version = h.get('x-tracker-version') || '';
  const part = Number(h.get('x-part'));
  const parts = Number(h.get('x-parts'));
  if (!['game', 'bundle'].includes(kind) || !ID.test(clientId) || !TOKEN.test(ref) || !TOKEN.test(name) ||
      !TOKEN.test(version) || !Number.isInteger(part) || !Number.isInteger(parts) ||
      parts < 1 || parts > 60 || part < 0 || part >= parts) {
    return reply(400, { error: 'bad headers' });
  }
  if (Number(h.get('content-length') || 0) > MAX_PART) return reply(413, { error: 'part too large' });
  const body = new Uint8Array(await request.arrayBuffer());
  if (body.length > MAX_PART) return reply(413, { error: 'part too large' });
  if (body.length < 18 || body[0] !== 0x1f || body[1] !== 0x8b) return reply(400, { error: 'expected gzip' });

  const ipHash = (await sha256((h.get('cf-connecting-ip') || '') + (env.IP_SALT || ''))).slice(0, 16);
  const mine = await env.DB.prepare(
    "SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS bytes FROM uploads WHERE ip_hash = ? AND received_at > datetime('now', '-1 day')"
  ).bind(ipHash).first();
  if (mine.n >= PER_IP_DAY.count || mine.bytes + body.length > PER_IP_DAY.bytes) {
    return reply(429, { error: 'daily upload limit reached' });
  }
  const all = await env.DB.prepare(
    "SELECT COALESCE(SUM(size), 0) AS bytes FROM uploads WHERE received_at > datetime('now', '-1 day')"
  ).first();
  if (all.bytes + body.length > ALL_DAY_BYTES) return reply(503, { error: 'server busy, try tomorrow' });

  const result = await env.DB.prepare(
    `INSERT OR IGNORE INTO uploads (received_at, kind, tracker_version, client_id, ref, name, part, parts, ip_hash, size, body)
     VALUES (datetime('now'), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
  ).bind(kind, version, clientId, ref, name, part, parts, ipHash, body.length, body).run();
  return reply(200, { ok: true, duplicate: result.meta.changes === 0 });
}

export const onRequest = () => reply(405, { error: 'POST only' });
