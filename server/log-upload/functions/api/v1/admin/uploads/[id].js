// GET /api/v1/admin/uploads/<id>: the stored gzip bytes of one upload part.
export async function onRequestGet({ params, env }) {
  const row = await env.DB.prepare('SELECT body FROM uploads WHERE id = ?').bind(Number(params.id)).first();
  if (!row) return new Response('not found', { status: 404 });
  return new Response(new Uint8Array(row.body), { headers: { 'content-type': 'application/gzip' } });
}
