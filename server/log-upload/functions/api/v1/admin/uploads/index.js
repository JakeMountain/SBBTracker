// GET /api/v1/admin/uploads?after=<id>: list uploads newer than an id (no bodies).
// DELETE /api/v1/admin/uploads?client=<client id>: remove everything one install sent.
export async function onRequestGet({ request, env }) {
  const after = Number(new URL(request.url).searchParams.get('after') || 0);
  const { results } = await env.DB.prepare(
    `SELECT id, received_at, kind, tracker_version, client_id, ref, name, part, parts, size
     FROM uploads WHERE id > ? ORDER BY id LIMIT 1000`
  ).bind(after).all();
  return Response.json(results);
}

export async function onRequestDelete({ request, env }) {
  const client = new URL(request.url).searchParams.get('client') || '';
  if (!client) return new Response('client required', { status: 400 });
  const result = await env.DB.prepare('DELETE FROM uploads WHERE client_id = ?').bind(client).run();
  return Response.json({ deleted: result.meta.changes });
}
