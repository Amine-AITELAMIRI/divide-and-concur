// Scheduled only: no public fetch endpoint, secrets, project data, or AI calls.
export default {
  async scheduled() {
    const started = Date.now();
    const response = await fetch('https://project-organizer-uld7.onrender.com/api/health', {
      headers: {'User-Agent': 'DivideAndConcur-HealthCheck/1.0', 'Cache-Control': 'no-cache'},
      redirect: 'manual',
      signal: AbortSignal.timeout(90000),
    });
    if (!response.ok || (await response.json()).ok !== true) {
      throw new Error(`Backend health check failed (${response.status})`);
    }
    console.log(JSON.stringify({event: 'backend_health', status: response.status, elapsed_ms: Date.now() - started}));
  },
};
