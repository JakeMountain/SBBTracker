// Everything under /api/v1/admin needs the maintainer's token (a Pages secret).
function same(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export async function onRequest({ request, env, next }) {
  const given = (request.headers.get('authorization') || '').replace(/^Bearer /, '');
  if (!env.ADMIN_TOKEN || !same(given, env.ADMIN_TOKEN)) return new Response('unauthorized', { status: 401 });
  return next();
}
