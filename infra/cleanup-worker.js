// Scheduled only; no public HTTP endpoint or project data is exposed.
export default {
  async scheduled(_event, env) {
    const response = await fetch(`${env.BACKEND_ORIGIN}/api/internal/cleanup`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${env.CLEANUP_SECRET}` },
      signal: AbortSignal.timeout(180000),
    });
    if (!response.ok) {
      console.error(JSON.stringify({ event: 'cleanup_failed', status: response.status }));
      throw new Error('Scheduled cleanup failed');
    }
    await response.body?.cancel();
    console.log(JSON.stringify({ event: 'cleanup_completed' }));
  },
};
